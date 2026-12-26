// The page's side of tests/test_lanes.py: nine chats that watch, lose their connection and come back like hub/static/chat.js.
import {createInterface} from "node:readline";
import {readFileSync} from "node:fs";
const [,,base,...chats]=process.argv;
const real=globalThis.fetch,counts={lanes:0,watches:0,direct:0};
globalThis.fetch=(route,options)=>{
  if(route==="/controller/watch"){counts.watches++;if(!options.headers["X-Lane"])counts.direct++;}
  if(route==="/controller/lane"&&!options.body.includes("drop"))counts.lanes++;
  const {mode,redirect,cache,...rest}=options;
  return real(base+route,{...rest,headers:{...rest.headers,"User-Agent":process.env.AGENT}}).then(answer=>{
    if(route==="/controller/lane"&&!options.body.includes("drop")&&!!answer.headers.get("content-encoding")!==process.env.AGENT.startsWith("Chrome"))throw new Error("packed or not");
    return answer;
  });
};
let ahead=0;
const now=Date.now.bind(Date);
Date.now=()=>now()+ahead;
const {stream}=await import("data:text/javascript,"+encodeURIComponent(readFileSync(new URL("../hub/static/lane.js",import.meta.url),"utf8")));
const lines=createInterface({input:process.stdin})[Symbol.asyncIterator]();
const say=async words=>{console.log(words);await lines.next();};
const sleep=ms=>new Promise(done=>setTimeout(done,ms));
const must=(ok,what)=>{if(!ok){console.error("FAILED: "+what,JSON.stringify(counts));process.exit(1);}};
const post=(ticket,signal,target)=>stream("/controller/watch",{method:"POST",signal,headers:{"X-Hub":"1","Content-Type":"application/json"},body:JSON.stringify({ticket,target})});
const have=Object.fromEntries(chats.map(c=>[c,[]])),live=new Map(),begun=Object.fromEntries(chats.map(c=>[c,0]));
let ending=false;
async function watch(chat){
  if(ending||live.has(chat))return;
  const active=new AbortController();
  live.set(chat,active);
  try{
    const res=await post("good",active.signal,chat);
    must(res.ok&&res.status===200,"status "+res.status);
    const reader=res.body.pipeThrough(new TextDecoderStream()).getReader();
    let pending="";
    for(;;){
      const {done,value}=await reader.read();
      if(done||live.get(chat)!==active)break;
      const parts=(pending+value).split("\n");
      pending=parts.pop();
      for(const part of parts){
        const data=JSON.parse(part);
        if(data.turns){have[chat]=data.turns;begun[chat]++;}
        if(data.message)have[chat].push(data.message);
      }
    }
  }catch{/* Broken or left. */}
  if(live.get(chat)===active){live.delete(chat);setTimeout(watch,100,chat);}
}
const leave=chat=>{const active=live.get(chat);live.delete(chat);active?.abort();};
const again=async(name,what,limit=9000)=>{
  const before={...begun},end=now()+limit;
  await what();
  while(chats.some(c=>begun[c]<=before[c])){must(now()<end,"not every chat came back: "+name);await sleep(20);}
};
await again("start",async()=>chats.forEach(watch));
await say("streams 9");
must(counts.lanes===1&&counts.direct===0,"one lane for all");
// A refusal arrives as the answer it is.
const refused=await post("bad",undefined,chats[0]);
must(refused.status===409&&(await refused.json()).error.length>3,"the refusal");
await sleep(300);
await again("cut",()=>say("cut"));
await say("streams 9");
await again("restart",()=>say("restart"));
await say("streams 9");
// Two leave alone, the others go on without a new start.
const before={...begun};
leave(chats[0]);leave(chats[1]);
await say("streams 7");
must(chats.slice(2).every(c=>begun[c]===before[c]),"the others were not disturbed");
watch(chats[0]);watch(chats[1]);
await say("streams 9");
// The page is hidden and comes back: everything ends, and one lane opens again.
const lanes=counts.lanes;
await again("hidden",async()=>{chats.forEach(leave);await say("streams 0");chats.forEach(watch);});
must(counts.lanes===lanes+1,"one new lane");
// The phone slept: the connection is dead, and nobody says so.
await say("still");
await sleep(1000);  // What was still under way counts as a sign of life, and then the page waits 25 seconds more.
await again("slept",async()=>{ahead+=30000;},15000);
await say("quiet");
await sleep(700);
ending=true;
// Pipe stdout is non-blocking in Node, so wait for the whole line before exiting.
process.stdout.write("have "+JSON.stringify(have)+"\n",()=>process.exit(0));
