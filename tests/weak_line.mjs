// Each run has its own module state. Only the clock, network, DOM and unrelated widgets are doubles.
import {setup} from "./harness.mjs";
const kind=process.argv[2],env=setup(Array.from({length:kind==="crowd"?10:1},
  (_,n)=>({id:n?"room"+n:"host",kind:"controller",name:"Room "+n})));
document.documentElement.lang="en";
let [delay,rate]=({home:[300,300],switch:[300,300],slow:[4000,20],edge:[8000,20]})[kind]||[1000,80];
let now=0,id=0,wire=0,lanes=0,login=null;
// Responses share a downlink. The crowd case has ten chats over multiplexed HTTP.
function transfer(done,size){
  wire=Math.max(wire,now+delay)+size/rate;
  setTimeout(done,wire-now);
}
const timers=new Map(),seconds=()=>+(now/1000).toFixed(3);
Date.now=()=>1800000000000+now;
Object.defineProperty(globalThis,"performance",{value:{now:()=>now}});
globalThis.setTimeout=(fn,ms)=>{timers.set(++id,{fn,at:now+ms});return id;};
globalThis.setInterval=(fn,ms)=>{const key=setTimeout(fn,ms);timers.get(key).period=ms;return key;};
globalThis.clearTimeout=globalThis.clearInterval=key=>timers.delete(key);
AbortSignal.timeout=ms=>{
  const stop=new AbortController();
  setTimeout(()=>stop.abort(),ms);
  return stop.signal;
};
async function run(end){
  for(;;){
    await new Promise(done=>setImmediate(done));
    sample();
    const next=[...timers].sort((a,b)=>a[1].at-b[1].at)[0];
    if(!next||next[1].at>end)break;
    const [key,event]=next;
    now=Math.max(now,event.at);
    if(event.period)event.at=now+event.period;
    else timers.delete(key);
    event.fn();
    sample();
  }
  now=end;
  sample();
}
let panel,state=null,words=null,sent=null,checks=0,down=false,expired=false,cut=true,lane;
const requests=new Set(),states=[];
globalThis.paint=data=>{if(data.turns.length)words??=seconds();};
function sample(){
  if(!panel)return;
  const here=panel.querySelector("#presence");
  const value=here.textContent;
  if(value!==states.at(-1))states.push(value);
  if(__drafts["chat/host"].saved.some(x=>x.startsWith("sent:")))sent??=seconds();
}
const bytes=new TextEncoder(),line=value=>JSON.stringify(value)+"\n";
const page={state:"idle",turns:[{id:"m1",messages:[{id:1,text:"a".repeat(16000)}]}]};
const pages=[];
let attempts=0,thumbsAsked=0;
globalThis.fetch=(url,{body,signal,headers}={})=>new Promise((resolve,reject)=>{
  const action=url.split("/").at(-1),data=body&&JSON.parse(body);
  if(action==="status")checks++;
  if(action==="send")requests.add(data.request);
  if(down)return reject(new TypeError());
  let stream;
  signal?.addEventListener("abort",()=>{const e=new DOMException("aborted","AbortError");stream?.error(e);reject(e);});
  const reply=(text,status=200)=>transfer(()=>resolve(new Response(text,{status})),text.length);
  if(["board","moved","busy"].includes(kind)){
    const offset=action==="index"?0:Number(url.split("/").at(-2));
    pages.push(offset);
    const text=JSON.stringify({rows:["b".repeat(40000)],next:offset===2?null:offset+1,stamp:"s"});
    if(offset===2&&cut){cut=false;return kind==="moved"?reply("{}",409):kind==="busy"?reply("{}",503):reply(text.slice(0,20000));}
    return reply(text);
  }
  if(action==="asset")return ++thumbsAsked===1?setTimeout(()=>reject(new TypeError()),delay):reply("x".repeat(4000));
  if(expired)return setTimeout(()=>resolve(new Response('{"error":"Sign in again"}',{status:401})),delay);
  if(action==="status")return reply(JSON.stringify({ticket:"t",boot:"a",binding:"b",lazy:true,canSteer:true,state:"idle",models:{},pad:"x".repeat(2000)}));
  if(action==="history")return reply(line(page));
  if(action==="send"){
    if(kind==="lost"&&cut){cut=false;return;}
    return reply(line({accepted:true,turn:"m2"}));
  }
  if(action==="lane"&&kind==="reset")return setTimeout(()=>reject(new TypeError()),delay);
  if(action==="lane"&&data.drop)return reply("{}");
  const join=headers["X-Lane"];
  if(join)reply("",202);
  else {
    const response=new Response(new ReadableStream({start(c){stream=c;}}));
    setTimeout(()=>resolve(response),delay);
  }
  if(action==="lane")lanes++;
  if(kind==="proxy")return; // Headers arrive, infinite bodies are buffered.
  if(action==="lane"){
    lane=stream;
    transfer(()=>{if(!signal.aborted)stream.enqueue(bytes.encode(line({}).padStart(2049)));},2049);
    return;
  }
  const n=join&&Number(join.split("/")[1]),out=join?lane:stream;
  const first=data.mode==="background"?{state:"idle",background:true}:page;
  let text=join?line({id:n,status:200})+line({id:n,data:line(first)}):line(first);
  const half=kind==="cut"&&cut;
  if(half){cut=false;text=text.slice(0,text.length/2);}
  transfer(()=>{
    if(signal.aborted)return;
    out.enqueue(bytes.encode(text));
    if(half)out.error(new TypeError());
    else {
      const beat=setInterval(()=>{
        if(signal.aborted)return clearInterval(beat);
        const pulse=line({syncedAt:Date.now()});
        out.enqueue(bytes.encode(join?line({id:n,data:pulse}):pulse));
      },5000);
    }
  },text.length);
});
globalThis.IntersectionObserver=class{
  constructor(show){this.show=show;}
  observe(target){queueMicrotask(()=>this.show([{target,isIntersecting:true}]));}
  unobserve(){}
};
globalThis.Image=class{};
if(["board","moved","busy"].includes(kind)){
  const {store,load}=await import("./board.js");
  load("host");
  await run(0);
  while(!store.host&&now<30000)await run(now+50);
  console.log(JSON.stringify({pages,rows:store.host?.rows.length,time:seconds()}));
}else if(kind==="files"){
  const {sender}=await import("./uploads.js"),{thumbs}=await import("./thumbs.js");
  let uploaded,shown;
  globalThis.XMLHttpRequest=class{
    upload={};
    open(){} setRequestHeader(){}
    send(file){
      const lost=++attempts===1;
      setTimeout(()=>{
        if(lost)this.onerror();
        else{this.status=200;this.responseText='{"id":"0123456789abcdef","name":"a.jpg","size":80000}';this.onload();}
        this.onloadend();
      },delay+file.size/rate);
    }
  };
  globalThis.Image=class{set src(url){if(url)shown=seconds();}};
  const file={name:"a.jpg",size:80000,id:"file"},small=thumbs({},(_,signal)=>fetch("asset",{signal}));
  small.tiny(file,"");
  const upload=sender("host",()=>"t")(file,new AbortController().signal,()=>{}).then(file=>{uploaded=seconds();return file;});
  await run(10000);
  console.log(JSON.stringify({attempts,thumbsAsked,uploaded,shown,ok:!!small.known(file)&&(await upload).id==="0123456789abcdef"}));
}else{
  const query=document.querySelector;
  document.querySelector=s=>s==='meta[name="sign-in"]'?{content:"device"}:query(s);
  location.replace=url=>{if(url==="/login")login??=seconds();};
  await import("./devices.js");
  const {startChats,chat,panelOf}=await import("./chat.js");
  startChats();
  panel=chat();
  for(const t of __targets.slice(1))panelOf(t.id).isConnected=false;
  Object.defineProperty(panel.querySelector("#presence").dataset,"state",{set(v){if(v==="ready")state??=seconds();}});
  const field=panel.querySelector("textarea");
  function write(){field.value="hello";field.oninput();panel.querySelector("form").onsubmit({preventDefault(){}});}
  const sleep={minute:60000,night:32400000}[kind],outage={switch:500,short:5000,tunnel:600000}[kind];
  if(sleep||outage||kind==="expired"){
    await run(5000);
    if(!words)throw Error("no old page");
    page.turns[0].id="m3";page.turns[0].messages[0].id=3;
    words=state=null;checks=0;states.length=0;
    if(outage){
      down=true;env.fireWin("offline");
      setTimeout(()=>{down=false;if(kind==="switch")[delay,rate]=[1000,80];env.fireWin("online");},outage);
    }else{
      document.hidden=true;env.fireDoc("visibilitychange");
      now+=sleep||60000;
      expired=kind==="expired";
      document.hidden=false;env.fireDoc("visibilitychange");
    }
  }
  const start=now,notice=!panel.querySelector(".chat-head").hidden;
  write();
  await run(start+(expired?2000:(outage||0)+125000));
  const since=t=>t===null?null:+(t-start/1000).toFixed(3);
  console.log(JSON.stringify({words:since(words),state:since(state),sent:since(sent),notice,warned:states.some(s=>s.includes("Reconnecting")),ids:requests.size,checks,lanes,login:since(login),states,cleared:globalThis.cleared||false}));
}
