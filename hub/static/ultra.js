import {serverNow,syncClock} from "./clock.js";
import {english,language,large,lower,many,roundPercent,say,seatName,starter,tr} from "./lang.js";
import {searchFor,ago,ahead,answer,api,esc,age,isOld,patience,reach,when,source,tick,opt,empty} from "./ui.js";
import {agentFor,controllerStatus,linkFor,newSession,sessionNote,standingIn} from "./rules.js";
import {providers,targets} from "./targets.js";
import {richText} from "./media.js";
import {attachmentsBlock,chat,noteOf,panelOf,startChats} from "./chat.js";
import {crewLine,helpersBox,helping,showHelpers,startOverview,tasksPage,who} from "./overview.js";
import {decisionCounts} from "./attention.js";
import {dispose,thumbnails,viewer} from "./ultra-viewer.js";
import {newProject} from "./newproject.js";
import {shiftDialog} from "./shift.js";
import {picturesPage} from "./pictures.js";
import {pushable} from "./putaway.js";
import {gate,promptSwitch,tongue,tongueOf} from "./prompts.js";
import {all as written,forget,kept,read,ready as gathered,write} from "./drafts.js";
import {background,startBackgrounds} from "./backgrounds.js";
import {avatar,face,looksPanel,picked,seat,styleSheet} from "./faces.js";
import {briefCard,briefPage,freshly} from "./brief.js";
import {healthPage} from "./health.js";
import {backTo,placeOf,reportsPage,tabName} from "./reports.js";
import {sayThis,startFloating} from "./floating.js";
import {desktopRow,startDesktop} from "./desktop.js";
import {cameBack,cloudRow} from "./cloud.js";
import {devicesRow} from "./devices.js";
import {pluginsPanel} from "./plugins.js";
import {startSwitcher} from "./switcher.js";
import {alsoCalled,called as titleOf,other,renew,toRead,whenShown} from "./shown.js";
import {sunSwitch} from "./phone.js";

// What this page keeps in the browser begins with the short name of the Hub.
const HUB=document.documentElement.dataset.hub;
const $ = selector => document.querySelector(selector);
// One set: a line of the same strength with round ends, drawn between 3 and 21, so all look equally large.
const icons = {
 list:"m3.2 6.4 1.5 1.5 2.6-2.9M3.2 12.3l1.5 1.5 2.6-2.9M5 18.3h.01M11 6.5h9.5M11 12.4h9.5M11 18.3h6",
 // The sun over the hills is a star.
 image:"M6 4.5h12A2.5 2.5 0 0 1 20.5 7v10a2.5 2.5 0 0 1-2.5 2.5H6A2.5 2.5 0 0 1 3.5 17V7A2.5 2.5 0 0 1 6 4.5zM3.9 17.6l4.7-4.9a1.5 1.5 0 0 1 2.2 0l2.4 2.6 1.3-1.3a1.5 1.5 0 0 1 2.1 0l3.7 3.7M15.8 6.8q0.27 1.63 1.9 1.9-1.63 0.27-1.9 1.9-0.27-1.63-1.9-1.9 1.63-0.27 1.9-1.9z",
 settings:"M3.5 7.5h4.2m4.6 0h8.2M3.5 16.5h8.2m4.6 0h4.2M12.3 7.5a2.3 2.3 0 1 1-4.6 0 2.3 2.3 0 0 1 4.6 0zM16.3 16.5a2.3 2.3 0 1 1-4.6 0 2.3 2.3 0 0 1 4.6 0z",
 pin:"M8.6 3.5h6.8M9.8 3.5v5.2l-3 3.9a1 1 0 0 0 .8 1.6h8.8a1 1 0 0 0 .8-1.6l-3-3.9V3.5M12 14.2v6.3",
 layers:"M11.3 3.8a1.6 1.6 0 0 1 1.4 0l7.2 3.5a.6.6 0 0 1 0 1l-7.2 3.5a1.6 1.6 0 0 1-1.4 0L4.1 8.3a.6.6 0 0 1 0-1zM3.8 12.3l7.5 3.7a1.6 1.6 0 0 0 1.4 0l7.5-3.7M3.8 16.3l7.5 3.7a1.6 1.6 0 0 0 1.4 0l7.5-3.7",
 // A helper has cat ears.
 agent:"M4.6 5.3c0-.9 1-1.3 1.6-.8L9.1 7a9.8 9.8 0 0 1 5.8 0l2.9-2.5c.6-.5 1.6-.1 1.6.8v7.3c0 4-3.3 7-7.4 7s-7.4-3-7.4-7zM9.3 12.1v1.1M14.7 12.1v1.1M10.6 15.6q.7.8 1.4 0 .7.8 1.4 0",
 plus:"M12 5v14M5 12h14",close:"M6.5 6.5l11 11M17.5 6.5l-11 11",
 search:"M17.5 11a6.5 6.5 0 1 1-13 0 6.5 6.5 0 0 1 13 0zM15.8 15.8l4.4 4.4M7.9 11A3.1 3.1 0 0 1 11 7.9",
 menu:"M4 7h16M4 12h16M4 17h10",
 archive:"M4.5 4.5h15a1 1 0 0 1 1 1v3a1 1 0 0 1-1 1h-15a1 1 0 0 1-1-1v-3a1 1 0 0 1 1-1zM5 9.5v8a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2v-8M10 13.3h4",
 right:"m9.5 6 6 6-6 6",down:"m6 9.5 6 6 6-6",up:"M12 19.5V5M5.5 11.5 12 5l6.5 6.5",
 clock:"M20.5 12a8.5 8.5 0 1 1-17 0 8.5 8.5 0 0 1 17 0zM12 7.2V12l3.2 2",
 check:"m5 12.5 4.5 4.5L19 7.5",
 refresh:"M20 11.5A8.1 8.1 0 0 0 5.5 7.2L4 9M4 4.7V9h4.3M4 12.5a8.1 8.1 0 0 0 14.5 4.3L20 15M20 19.3V15h-4.3",
 sun:"M16 12a4 4 0 1 1-8 0 4 4 0 0 1 8 0zM12 3v2M12 19v2M3 12h2M19 12h2M5.6 5.6 7 7M17 17l1.4 1.4M18.4 5.6 17 7M7 17l-1.4 1.4",
 pulse:"M2.5 12h4l2.6-6.5 4.7 13 2.6-6.5h5.1",
 brush:"M20 4c-4.3 1.5-8.3 4.7-10.7 8.6l2.1 2.1C15.3 12.3 18.5 8.3 20 4zM8.9 13.3a3.1 3.1 0 0 0-3.2 3c0 1.6-.7 2.5-2.2 2.9 2.5 1.6 7.7 1.3 7.8-3.2M18.4 15.0q0.34 2.06 2.4 2.4-2.06 0.34-2.4 2.4-0.34-2.06-2.4-2.4 2.06-0.34 2.4-2.4z",
 book:"M12 6.2C9.8 4.6 6.9 4.2 4 4.7a.9.9 0 0 0-.8.9v11.8c0 .6.5 1 1.1.9 2.7-.4 5.4 0 7.7 1.7 2.3-1.7 5-2.1 7.7-1.7.6.1 1.1-.3 1.1-.9V5.6a.9.9 0 0 0-.8-.9c-2.9-.5-5.8-.1-8 1.5zM12 6.2V20",
 page:"M13.5 3.5H7a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V9zM13.5 3.5V7a2 2 0 0 0 2 2H19M9 13h6M9 16.5h4"
};
// Closed shapes. ultra.css fills them faintly.
const duo=new Set(["image","settings","pin","layers","agent","search","archive","clock","brush","book","page","sun"]);
const icon = name => '<svg class="i'+(duo.has(name)?' duo':'')+'" aria-hidden="true" viewBox="0 0 24 24"><path d="'+icons[name]+'"/></svg>';
document.querySelectorAll("[data-icon]").forEach(node => node.innerHTML = icon(node.dataset.icon));
if(/Mac|iPhone|iPad/.test(navigator.platform)){$("kbd").textContent="⌘ K";$("#searchOpen").title=$("#searchOpen").title.replace("Ctrl K","⌘ K");}


// Each controller runs one workspace. An agent only has a chat inside its parent workspace: no tab, board or tools.
const projects=Object.fromEntries(targets.filter(t=>t.kind==="controller").map(t=>[t.id,t.title]));
const agents=new Map(targets.filter(t=>t.kind==="agent").map(t=>[t.id,t]));
const agentsOf=s=>[...agents.values()].filter(a=>a.parent===s);
// The picture agent has a brush until the owner gives it a face. A session that a project connects itself wears one of its model.
const agentFace=a=>a.ai?face(a.ai,"chat/"+a.id):face(agentFor(a.id),"chat/"+a.id,icon("brush"));
const chatFace=id=>agents.has(id)?agentFace(agents.get(id)):face(agentFor(id),"chat/"+id);
// The pages that a project brings along come with the table, see hub/extras.py. Their names are said by the server.
const pages=Object.fromEntries(targets.map(t=>[t.id,t.page||{}]));
const named=names=>Object.fromEntries(Object.entries(names||{}).map(([key,name])=>[key,say(name)]));
const tools={
 host:{plan:tr`Plan`,requests:tr`Resource requests`,server:tr`Hardware and services`,projects:tr`Projects and agents`,storage:tr`Storage`,usage:tr`Usage and quota`,contexts:tr`Context size`,accounts:tr`AI accounts`,rules:tr`General rules`,git:"Git",files:tr`Files`,mcp:tr`MCP tools`}
};
// Any other workspace starts without tools of its own. The colours come with the table.
const shortNames=Object.fromEntries(targets.filter(t=>t.short).map(t=>[t.id,t.short]));
for(const s in projects)tools[s]??=named(pages[s].tools);
// The server writes the name of this Hub into the page.
const brand=$("#home>span").textContent;
const colours=styleSheet();
const colour=()=>colours.replaceSync(targets.filter(t=>t.colour).map(t=>`[data-space="${t.id}"]{--space:${t.colour}}`).join("\n"));
colour();
const states={active:tr`In progress`,blocked:tr`Blocked`,review:tr`In review`,paused:tr`Paused`,queued:tr`Queued`,done:tr`Done`};
const scopes=Object.keys(projects), store={}, offline={}, loads={}, draft=new Map(), positions=new Map(), temps=new Map();
const view=$("#view"),sheet=$("#sheet"),panel=$("#panel"),main=$("main");
const uid=()=>Array.from(crypto.getRandomValues(new Uint8Array(16)),b=>b.toString(16).padStart(2,"0")).join("");
const jump=(path,text,cls="soft")=>`<button type="button" class="${cls}" data-go="${esc(path)}">${text}</button>`;
const chatPath=s=>"chat/"+s, taskPath=t=>"task/"+t.space+"/"+t.id, toolPath=(s,k)=>s==="host"?k:"tool/"+s+"/"+k;
const all=()=>scopes.flatMap(s=>store[s]?.rows||[]);
function label(t){
  if(t.held)return tr`Paused, to be checked`;
  if(t.state!=="active")return states[t.state]||tr`Status not confirmed`;
  if(!t.startedAt)return t.acceptedAt?(tr`Accepted`+" · "+tr`not started`):(tr`Logged`+" · "+tr`start not confirmed`);
  const age=serverNow()/1000-t.at;
  return age>=-30&&age<600?tr`Running`:(tr`In progress`+" · "+tr`current state unknown`);
}
const unfolded=new Set();
// The owner mostly talks to the controller, so the task box starts shut and remembers being opened.
try{if(localStorage.getItem(HUB+"-tasks")==="open")unfolded.add("tasks");}catch{/* Private window. */}
// Tasks and reports have no workspace in their address, so a page that loads again asks for the last one.
const LAST=HUB+"-space";
let space="host",current="",previous="chat/host",epoch=0,editor=null,card=null,pinned=false,dashboard;
try{if(scopes.includes(sessionStorage.getItem(LAST))){space=sessionStorage.getItem(LAST);previous=chatPath(space);}}catch{/* Private window: begin with the host. */}
// Where somebody reads. A reload keeps the place of a page for reading, see leaving().
const READING=/^briefing(\/|$)/,PLACE=HUB+"-place";
try{const kept=JSON.parse(sessionStorage.getItem(PLACE));if(kept)positions.set(...kept);sessionStorage.removeItem(PLACE);}catch{/* Nothing was kept. */}
function remember(){
  const box=view.querySelector(".workspace,.dialogue,#flow");
  if(box&&current)positions.set(current,box.matches(".reports-page")?placeOf(box):box.scrollTop);
}
function leaving(){
  remember();
  try{if(READING.test(current)&&positions.has(current))sessionStorage.setItem(PLACE,JSON.stringify([current,positions.get(current)]));}catch{/* Private window. */}
}
const LONG_AWAY=300000;
let toastId,liveId;
function toast(text,undo,label=tr`Undo`,stay=9000){
  clearTimeout(toastId);clearTimeout(liveId);
  const pic=$("dialog.picture-viewer[open] .picture-status");
  const hide=()=>{
    clearTimeout(toastId);clearTimeout(liveId);
    $("#toast").hidden=true;$("#toastLive").textContent="";
    if(pic&&pic.textContent===text)pic.textContent="";
  };
  $("#undo").hidden=!undo;$("#undo").textContent=label;
  $("#undo").onclick=()=>{hide();undo();};
  $("#toast span").textContent=text;
  const spoken=undo&&label&&!text.toLowerCase().includes(label.toLowerCase())?text+" · "+label:text;
  $("#toastLive").textContent="";
  liveId=setTimeout(()=>{$("#toastLive").textContent=spoken;},0);
  // An open window lies over it, so its own line says it as well.
  if(sheet.open&&!undo)$("#problem").textContent=text;
  if(pic&&!undo)pic.textContent=text;
  $("#toast").hidden=false;
  toast.hide=hide;
  toastId=setTimeout(hide,undo?stay:5500);
}
// A field takes only what fits and drops the end of a long text without a word.
document.addEventListener("paste",e=>{
  const field=e.target,most=field.maxLength;
  if(!(most>0)||e.defaultPrevented)return;
  const text=e.clipboardData.getData("text/plain").replaceAll("\r\n","\n"),room=most-field.value.length+field.selectionEnd-field.selectionStart;
  if(text.length>room)toast(tr`This field holds ${most} characters. The last ${text.length-room} ${many(text.length-room,"character was","characters were")} left out. You can save it as a file and drag it into the chat.`);
});
// A short field takes no more letters at its end. The window says so instead of doing nothing.
sheet.addEventListener("beforeinput",({target:f,data})=>{
  const full=data&&f.maxLength>0&&f.value.length-(f.selectionEnd-f.selectionStart)+data.length>f.maxLength;
  $("#problem").textContent=full?tr`At most ${f.maxLength} characters fit here.`:"";
});
function modal(title,html){
  $("#heading").textContent=title;
  $("#problem").textContent="";
  panel.innerHTML=html;
  if(!sheet.open)sheet.showModal();
}
function report(err){
  if(sheet.open)$("#problem").textContent=err.message;
  else toast(err.message);
}
function guarded(action,fallback){
  return async event=>{
    const button=event.currentTarget;
    if(button.inert)return;
    const held=document.activeElement===button||button.contains(document.activeElement)?document.activeElement:null;
    button.inert=true;
    try{await action(event);}
    catch(err){report(err);}
    finally{
      button.inert=false;
      const next=held&&held.isConnected&&held.disabled?fallback?.():held;
      const box=next?.closest("dialog");
      if(next&&next.isConnected&&!next.disabled&&(!box||box.open)&&(!document.activeElement||document.activeElement===document.body))next.focus({preventScroll:true});
    }
  };
}
async function post(target,fields,route="task",signal=fields.op==="ask"?undefined:patience()){  // Only an AI may think for longer.
  const started=Date.now(),response=await reach(fetch("/controller/"+route,{method:"POST",mode:"same-origin",redirect:"error",cache:"no-store",signal,
    headers:{"Content-Type":"application/json","X-Hub":"1"},body:JSON.stringify({...fields,target})}));
  if(response.ok&&response.headers.get("Content-Type")?.startsWith("image/"))return response.blob();
  if(response.ok&&fields.action==="model")return response.arrayBuffer();
  return answer(Promise.resolve(response),tr`Not confirmed as sent`,started);
}
const requests=new Map();
async function submit(s,fields){
  const token=JSON.stringify([s,fields]);
  let receipt=requests.get(token);
  if(!receipt){
    const check=await post(s,{renew:true},"status");
    if(check.state!=="idle")throw Object.assign(new Error(tr`The controller is busy, so this was not sent. You can add it in the controller’s chat.`),{busy:true});
    if(!requests.has(token)){
      receipt=uid(); requests.set(token,receipt);
      try{
        const result=await post(s,{...fields,ticket:check.ticket,request:receipt});
        if(result.delivery==="sent")return result;
      }catch(err){
        if(err.status===400||err.status===409){requests.delete(token);throw err;}
      }
    }else receipt=requests.get(token);
  }
  let result;
  try{result=await post(s,{action:"lookup",request:receipt});}catch{}
  if(result?.delivery==="sent")return result;
  throw new Error(tr`It is unclear whether this arrived, and it was not sent again. Check the controller’s chat. Request ${receipt}`);
}
const statusText=s=>({idle:tr`Connected`,active:tr`Busy`,offline:tr`Disconnected`})[controllerStatus(s).state]||tr`Status unknown`;
const hubText=s=>[agentFor(s),statusText(s),newSession(s)].filter(Boolean).join(" · ");
const agentText=id=>linkFor(id)?agentFor(id)+" · "+linkFor(id).text:agentFor(id)+" · "+(newSession(id)||"Agent")+" · "+(controllerStatus(id).state==="active"?tr`Busy`:statusText(id));
// The mark before that line: at work, or cut off. Everyone else needs none.
const liveMark=id=>({busy:"working",active:"working",offline:"off"})[linkFor(id)?.link||controllerStatus(id).state]||"";
// Accounts in the top bar. The programs of Antigravity serve the Gemini models.
const accounts=Object.fromEntries(providers.filter(p=>!p.quiet).sort((a,b)=>(b.id==="claude")-(a.id==="claude")).map(p=>[p.id,p.bar])),makers=Object.fromEntries(providers.map(p=>[p.id,p.name]));
let availability=null;
function providerState(key){
  const passed=serverNow()/1000-availability?.at;
  const row=passed>=-30&&passed<600?availability.providers?.find(p=>p.id===key):null;
  const login=row?.login??row?.phase;
  if(key==="deepseek"){
    if(login==="rejected"||login==="ready"&&!dashboard?.quota?.deepseek?.day)return row;
    if(dashboard?.quota?.deepseek?.day)return {state:dashboard.payer?`Connected · used by ${dashboard.payer}`:"Connected",login:"ready"};
    return {state:"Pay as you go"};
  }
  // Only a current automatic reading proves a Grok sign-in.
  if(key==="grok"){
    if(login==="missing")return row;
    const q=dashboard?.quota?.grok;
    if(q&&!isOld(q)&&!q.manual)return {state:"Signed in",login:"ready"};
  }else{
    if(row?.state)return {state:row.state,login};
    if(scopes.some(s=>agentFor(s)===makers[key]&&["idle","active"].includes(controllerStatus(s).state)))return {state:"Controller connected",login:"ready"};
  }
  return {state:"Sign-in unknown"};
}
let providerCheck=0;
async function checkProviders(){
  const turn=++providerCheck,started=Date.now();
  let result=null;
  try{
    const res=await fetch("/controller/accounts",{method:"POST",headers:{"X-Hub":"1","Content-Type":"application/json"},
      mode:"same-origin",cache:"no-store",redirect:"error",signal:patience(15000),body:JSON.stringify({verify:true})});
    if(!res.ok)throw Error();
    syncClock(res,started);
    result=await res.json();
  }catch{/* No current reading. */}
  if(turn!==providerCheck)return;
  availability=result;
  status();
}
// What an account has left: the short form for the bar, and the rest of the sentence in its tooltip.
const renews=q=>q.reset?" · "+tr`resets ${when(q.reset)}`:"";
// The last number stands until its window ends, dimmed once it is old. After that nobody knows what is left.
const plan=(q,login)=>{
  const over=q?.reset&&q.reset*1000<=serverNow();
  return [login==="out"?tr`Signed out`:q&&!over?roundPercent(q.left)+"%":"—",
    !q?(" · "+tr`No reading yet`):over?(" · "+tr`past its reset time, no new reading yet`):" · "+tr`${q.left}% left, read ${age(q.at)}${renews(q)}`,q&&isOld(q)&&!over];
};
const grokPlan=q=>[isOld(q)?"—":roundPercent(q.left)+"%",tr`${!q?(" · "+tr`No reading yet`):isOld(q)?(" · "+tr`past its reset time, no new reading yet`):" · "+tr`${q.left}% left, ${q.manual?tr`entered`:tr`read`} ${age(q.at)}${renews(q)}`}. This is the quota of the Grok command line on this server. The website may show another number.`];
const money=q=>{
  const b=q?.balance,used=q?.tokens?" · "+tr`${few(q.tokens)} ${many(few(q.tokens),"token","tokens")} recorded, ${few(q.day)} in the last 24 hours`:"";
  const all=b?[b,...b.others||[]]:[],each=f=>all.map(m=>m.sign+f(m.total));
  return [b?each(n=>n&&Math.abs(n)<1?n.toFixed(2):b.others||Math.abs(n)>=100?Math.round(n):n.toFixed(1)).join("+"):"—",(b?" · "+tr`balance ${each(n=>n.toFixed(2)).join(" + ")}, ${age(b.at)}${isOld(b)?tr`, no newer balance`:""}`:(" · "+tr`balance not connected yet`))+used,b&&isOld(b)];
};
// What the translations of the last day took. The usage page has the parts.
const few=n=>n<(english?1e3:1e4)?String(n):large(n,v=>String(Number(v.toFixed(v>=100?0:1))));
const prompted=(q,speech=true)=>q?`<span class="signal prompts" title="${esc(tr`Translation in the last 24 hours (calls / tokens). Chinese to English ${q.english.calls} / ${few(q.english.tokens)}. English polishing ${q.polish.calls} / ${few(q.polish.tokens)}. Page into Chinese ${q.shown.calls} / ${few(q.shown.tokens)}. About $${q.dollars.toFixed(5)}`)}">${tr`Translation`}<b>${few(q.tokens)}</b></span>`:"";
// The title of the browser's tab: the number of the Decisions button goes first, so that it is seen while another tab is open.
let heading=document.title,undecided=0;
const tabTitle=()=>{const text=(undecided?`(${undecided}) `:"")+heading;if(document.title!==text)document.title=text;};
const permits=()=>Object.values(decisionCounts()).reduce((a,b)=>a+b,0);
// Every chat reports several times a minute, and most reports change nothing up here. Writing the same again draws the bar and its glass anew.
const drawn=new WeakMap(),fill=(el,html)=>{if(drawn.get(el)!==html){drawn.set(el,html);el.innerHTML=html;}},words=(el,text)=>{if(el.textContent!==String(text))el.textContent=text;};
const namedAs=(el,text)=>{if(el.getAttribute("aria-label")!==text)el.setAttribute("aria-label",text);};
function labelButton(el,text){
  if(el.title!==text)el.title=text;
  namedAs(el,text);
}
function diskNotice(){
  const box=$("#notice"),lines=(dashboard?.issues||[]).filter(i=>i.storage).map(i=>say(i.title));
  let link=box.querySelector("a[href='#storage']");
  if(!lines.length){link?.remove();return;}
  if(!link){
    link=document.createElement("a");
    link.href="#storage";
    box.append(link);
  }
  words(link," ⚠ "+lines.join(" · "));
}
function status(){
  const hardware=dashboard?.hardware, sample=hardware?.monitor?.latest;
  const ageSeconds=serverNow()/1000-sample?.at;
  const fresh=ageSeconds>=-30&&ageSeconds<=60;
  const memory=Number(hardware?.gpus?.[0]?.memory);
  const heat=n=>n>=90?"hot":n>=82?"warm":"";
  $("#hardware").hidden=!!dashboard?.lacks?.numbers;
  const value=(n,suffix)=>fresh&&Number.isFinite(n)?Math.round(n)+suffix:"—";
  const cpu=value(sample?.cpu_temp_c,"°"),gpu=value(sample?.gpu_temp_c,"°"),
    vram=value(memory>0&&Number.isFinite(sample?.gpu_mem_mib)?(memory-sample.gpu_mem_mib)/1024:null," G");
  const free=tr`<i>Free</i> VRAM`;
  const metric=(name,shown,tone="")=>`<span data-tone="${fresh?tone:""}">${name}<b>${shown}</b></span>`;
  const hasGpu=hardware?.gpus?.length||Object.keys(sample||{}).some(k=>k.startsWith("gpu_")&&Number.isFinite(sample[k]));
  const label=tr`Hardware and services`;
  fill($("#hardware"),sample?metric("CPU",cpu,heat(sample.cpu_temp_c))+(hasGpu?metric("GPU",gpu,heat(sample.gpu_temp_c))+metric(free,vram):""):label);
  namedAs($("#hardware"),label+(sample?" · CPU "+cpu:"")+(sample&&hasGpu?` · GPU ${gpu} · ${free.replace(/<[^>]*>/g,"")} ${vram}`:""));
  const hwTitle=tr`Hardware read ${when(sample?.at)}. Click for Hardware and services`;
  if($("#hardware").title!==hwTitle)$("#hardware").title=hwTitle;
  const quota=dashboard?.quota||{},readings=[],hints=[],conn=$("#connections"),previous=drawn.get(conn);
  fill(conn,Object.entries(accounts).map(([key,name])=>{
    const {state,login}=providerState(key),q=quota[key==="neon"?"gemini":key];
    const [left,more,past]=key==="deepseek"?money(q):key==="grok"?grokPlan(q):plan(q,login),hint=name+" · "+say(state)+more;
    readings.push(name+" "+left);
    hints.push(hint);
    return `<span class="signal" data-state="${login==="ready"?"online":["out","missing","rejected"].includes(login)?"wrong":"unknown"}">${name}<b${past?" data-old":""}${/^\d+(?:\.\d+)?%$/.test(left)?` data-left="${parseInt(left)<15?"little":parseInt(left)<40?"some":"much"}"`:""}>${left}</b></span>`;
  }).join("")+prompted(quota.prompts,!dashboard?.lacks?.speech));
  if(quota.prompts)readings.push(tr`Translation`+" "+few(quota.prompts.tokens));
  namedAs($("#connections"),[tr`Usage and quota`,...readings].join(" · "));
  hints.forEach((hint,i)=>{const el=conn.children[i];if(el&&el.title!==hint)el.title=hint;});
  if(drawn.get(conn)!==previous)for(const b of conn.querySelectorAll("[data-left]"))b.style.setProperty("--left",parseFloat(b.textContent));
  if($("#modelStates")){
    fill($("#modelStates"),Object.entries(accounts).map(([key,name])=>`<p>${name}&emsp;${esc(say(providerState(key).state))}</p>`).join("")+"<small>"+tr`Sign-in checked: ${when(availability?.at)}`+" · "+tr`Being signed in says nothing about the quota left or the model that really runs.`+"</small>");
    fill($("#projectStates"),scopes.map(s=>`<p>${projects[s]}&emsp;${statusText(s)} · ${tr`board last read ${when(store[s]?.at)}`}</p>`).join(""));
  }
  // On a phone the bar has no room for the accounts. The list has the two that do most of the work.
  words($("#quotaRow small"),["claude","codex"].map(key=>accounts[key]&&accounts[key]+" "+plan(quota[key],providerState(key).login)[0]).filter(Boolean).join(" · "));
  const n=(dashboard?.asks||0)+permits();
  $("#pendingButton").classList.toggle("active",!!n);
  words($("#decisionCount"),n||"");
  labelButton($("#pendingButton"),n?tr`Decisions`+" · "+tr`${n} to decide`:tr`Decisions`);
  undecided=n;tabTitle();
  const news=dashboard?.reports||0;
  if($("#reportCount").hidden!==!news)$("#reportCount").hidden=!news;
  words($("#reportCount"),news>99?"99+":news);
  labelButton($("#briefs"),news?tr`Reports`+" · "+tr`${news} unread`:tr`Reports`);
  const put=(line,id,text)=>{words(line,text);line.closest(".room").title=newSession(id)&&tr`${newSession(id)}. It knows the brief, not the messages before.`;line.dataset.live=liveMark(id);};
  if($("#hubRoom small"))put($("#hubRoom small"),space,hubText(space));
  for(const row of document.querySelectorAll("#hosted [data-agent-chat]"))put(row.querySelector("small"),row.dataset.agentChat,agentText(row.dataset.agentChat));
  switcher.paint();
}
async function load(s,action,tries=0){
  const seq=loads[s]=(loads[s]||0)+1;
  try{
    const path="ultra/"+s+"/index";
    const before=store[s];
    const result=await api(path,action?"POST":"GET",action,before&&!action?{"X-Have":before.stamp}:{});
    if(result.same)result.rows=before.rows;
    while(result.next){
      if(loads[s]!==seq)return;
      let more;
      try{more=await api(path+"/"+result.next+"/"+result.stamp);}
      catch(err){
        // A broken transfer leaves the earlier pages valid. The server checks the stamp on every page.
        if(tries<3 && loads[s]===seq){
          tries++;
          if(err.away || err.status>=500)continue;
          if(err.status===409)return load(s,undefined,tries);
        }
        throw err;
      }
      result.rows.push(...more.rows);
      result.next=more.next;
    }
    if(loads[s]!==seq)return;
    store[s]=result;delete offline[s];
    if(!action&&before&&result.prefs.last>before.prefs.last){
      const unused=[...temps.values()].filter(t=>t.space===s&&!t.archived&&!t.busy&&!t.uncertain);
      for(const t of unused)release(t).then(()=>{if(current==="consult/"+s+"/"+t.id)consult(t);}).catch(report);
    }
    if(current===chatPath(s)){
      panelBrief(s);
    }
  }catch(err){
    if(action)throw err;
    if(loads[s]===seq)offline[s]=err.message;
  }
  if(s===space||$("#find").value.trim())rail();
  if(s===space){
    const latest=store[s]?.rows.find(t=>t.id===card?.id);
    if(card&&latest&&latest.revision!==card.revision){
      $("#notice").textContent=tr`The project has changed. Refresh to see the new version. Your draft is kept.`;
      diskNotice();
      for(const b of view.querySelectorAll("#review,#revise,#handoff,#formal,#send,#choose"))b.disabled=true;
    }
  }
  status();
}
async function prefs(s,op,value){
  if(!store[s])throw new Error(tr`The project is not connected yet`);
  await load(s,{version:store[s].prefs.version,op,value});
}
const unsentAsked=(s,id)=>{const old=read("consult/"+s+"/"+id);return old?{draft:old.text,tongue:old.tongue}:{};};
async function restoreConsultations(s){
  const {items}=await post(s,{op:"index"},"consult");
  if(!Array.isArray(items))return;
  await gathered;
  let added=false;
  for(const item of items){
    const id=item.room;
    if(!/^[a-f0-9]{32}$/.test(id)||temps.has(id))continue;
    added=true;
    const state=item.state;
    const status={answered:tr`Answered`,released:tr`Ended`,failed:tr`Not started`,busy:tr`Busy`,unknown:tr`Result not confirmed`,detached:tr`Subscription to be checked`}[state]||tr`Status unknown`;
    temps.set(id,{id,space:s,model:item.model,title:tr`Question ${id.slice(0,8)}`,messages:[],draft:"",...state==="answered"?unsentAsked(s,id):{},started:true,
      created:item.created,updated:item.updated,archived:item.archived,closed:state!=="answered",
      uncertain:["detached","unknown","busy"].includes(state),status});
  }
  if(added&&s===space)rail();
}
// A reading that was asked for before the owner read or answered something must not bring the old numbers back.
let counted=0;
let wrongClock=0,askedDashboard=0,gotDashboard=0;
async function readDashboard(){
  const n=++askedDashboard,before=counted,data=await api("ultra/host/dashboard","GET",null,{"X-Short":"1",...(dashboard?.stamp?{"X-Have":dashboard.stamp}:{})});
  if(n<gotDashboard)return;
  gotDashboard=n;
  // Warn only after two readings.
  wrongClock=Math.abs(ahead)>180?wrongClock+1:0;
  if(wrongClock===2)toast(ahead>0?tr`The clock of this device is ${Math.round(ahead/60)} min fast. Please set the clock.`:
    tr`The clock of this device is ${Math.round(-ahead/60)} min slow. Please set the clock.`,()=>{},tr`Got it`,60000);
  if(data.same){if(dashboard){await follow(dashboard);await opened(dashboard.opening);}return;}
  if(before!==counted&&dashboard){Object.assign(data,{reports:dashboard.reports,asks:dashboard.asks,spaces:dashboard.spaces});delete data.stamp;}
  dashboard=data;status();diskNotice();await follow(data);if(data===dashboard)await opened(data.opening);
}
// The owner has just read or answered something: the new total, and the number of each workspace.
function recount(what,total,by){
  counted++;
  if(dashboard){
    delete dashboard.stamp;
    dashboard[what]=total;
    for(const [s,room] of Object.entries(dashboard.spaces||{}))room[what]=by[s]||0;
  }
  status();
}
async function refreshBoards(){
  await Promise.allSettled([...scopes.map(s=>restoreConsultations(s)),...scopes.map(s=>load(s))]);
}
const narrow=matchMedia("(max-width:730px)"),upright=matchMedia("(orientation:portrait)");
// The top bar shows as much as its free room allows, the richest form first. ultra.css says what each word means.
const forms={wide:["words all brand line","words all brand","words all","words brand","words",""],
  tall:["big words all brand read","big words all read","big words all","words all","big words read","big words","words","big read","big",""]};
function fitBar(){
  const bar=$("body>header"),edge=q=>bar.querySelector(q).getBoundingClientRect();
  const fits=()=>{
    const nav=Math.max(...[...bar.querySelectorAll("#switch,#recent>*")].map(e=>e.getBoundingClientRect().right)),mid=edge("#status"),end=edge(".tools");
    return mid.left-nav>=9&&end.left-mid.right>=9&&end.right<=innerWidth-8&&edge("#connections").right<=mid.right+1;
  };
  delete bar.dataset.prompts;
  if(!narrow.matches)for(const form of forms[upright.matches?"tall":"wide"]){
    bar.dataset.bar=form;
    if(!fits())continue;
    // The tokens of the translations have their place on the usage page. Here they stand only where nothing gets smaller for them.
    bar.dataset.prompts="shown";
    if(!fits())delete bar.dataset.prompts;
    return;
  }
  bar.dataset.bar="corner";
}
function fold(shut){
  main.classList.toggle("noList",shut);
  const menu=$("#menu");
  menu.title=shut?tr`Show the sidebar`:tr`Hide the sidebar`;
  menu.setAttribute("aria-label",narrow.matches?tr`Show the sidebar`:menu.title);
  if(!narrow.matches)menu.setAttribute("aria-expanded",!shut);
}
function keep(shut){
  fold(shut);
  saved=shut?"shut":"open";
  try{localStorage.setItem(HUB+"-rail",saved);}catch{/* Private window: use the default next time. */}
}
function search(open){
  const label=$(".find"),box=$("#find"),back=!open&&!label.hidden&&(label.contains(document.activeElement)||$("#list").contains(document.activeElement)&&!!box.value);
  label.hidden=!open;
  $("#searchOpen").setAttribute("aria-expanded",open);
  if(open){box.focus();box.select();}
  else{
    if(box.value){box.value="";rail();}
    if(back)$("#searchOpen").focus();
  }
}
function sidebar(open){
  if(!narrow.matches){
    $("header").inert=$("#thread").inert=false;
    if(open)fold(false);
    return;
  }
  const back=!open&&main.classList.contains("showList")&&($("#rail").contains(document.activeElement)||document.activeElement===$("#cover"));
  main.classList.toggle("showList",open);
  $("header").inert=$("#thread").inert=open;
  $("#menu").setAttribute("aria-expanded",open);
  if(open){if(!$("#rail").contains(document.activeElement))$("#closeRail").focus();}
  else if(back)$("#menu").focus();
}
// The host shows each project's newest pictures until the owner puts them away. The project keeps its own entry.
const onShelf=s=>targets.find(t=>t.id===s)?.shelf!==false,onDesk=s=>onShelf(s)&&store[s]?.pictures&&!store[s].pictures.away;
// Pages of the project itself, from its row in config/hub.json. They open beside the Hub.
const pagesOf=s=>(targets.find(t=>t.id===s)?.links||[]).map(l=>({url:l.url,name:english?l.label:l.zh||l.label}));
async function putAway(s,away=true,id=store[s]?.pictures?.id){
  const set=store[s]?.pictures;
  if(!set||set.id!==id){rail();toast(tr`The project has changed. Refresh to see the new version. Your draft is kept.`);return false;}
  try{await api("pictures/"+s+"/"+set.id,"POST",{away});}
  catch(error){toast(tr`Could not put it away: ${error.message}`);rail();return false;}
  set.away=away;rail();
  // A list that was requested before this must not bring the row back.
  load(s).catch(()=>{});
  if(away)toast(tr`Removed from ${projects.host}. It is still in ${projects[s]}, and comes back when there are new pictures.`,()=>putAway(s,false,id));
  else toast(tr`Put back into ${projects.host}.`);
  return true;
}
let pushing=false;
const focusKey=e=>e&&JSON.stringify([e.id||"",e.closest?.("[data-key]")?.dataset.key||"",e.closest?.("[data-aides]")?.dataset.aides||"",Object.fromEntries(Object.entries(e.dataset||{}).filter(([k])=>k!=="state"))]);
function rail(){
  if(pushing)return;
  const data=store[space], pins=data?.prefs.pins||[], hidden=data?.prefs.hidden||{};
  const query=$("#find").value.trim().toLowerCase();
  if(!query)alsoCalled("","","");
  const filtered=searchFor(query);
  const room=(route,title,description,owner,at,pin=false,hub=false,live="",about="")=>`<button class="room" ${hub?'id="hubRoom"':""} aria-current="${route===current||route.startsWith("task/")&&current.startsWith(route+"/")}" data-go="${esc(route)}">
    ${face(owner,route)}<span class="fill"><span class="row">${pin?icon("pin"):""}<b class="fade fill">${about?toRead(title,about):esc(title)}</b>${at?ago(at):""}</span><small class="fade" data-live="${live}">${esc(description)}</small></span></button>`;
  const hosted=$("#hosted"),list=$("#list"),shelves=$("#shelves"),strip=$("#strip");
  const held=[hosted,list,shelves,strip].map(box=>{
    const at=document.activeElement;
    if(!box.contains(at))return null;
    const id=focusKey(at),idx=[...box.querySelectorAll("button")].filter(b=>focusKey(b)===id).indexOf(at);
    return idx<0?null:[box,id,idx];
  }).find(Boolean);
  const down=[...hosted.querySelectorAll("[data-aides]")].map(e=>[e.dataset.aides,e.scrollTop]);
  hosted.innerHTML=room(chatPath(space),tr`${projects[space]} controller`,hubText(space),agentFor(space),null,false,true,liveMark(space))+crewLine(space,icon)+helpersBox(space,icon)+
    agentsOf(space).map(a=>`<button class="room picture-room" data-agent-chat="${a.id}" aria-current="${current===chatPath(a.id)}" data-go="${chatPath(a.id)}">${agentFace(a)}
      <span class="fill"><b class="fade">${toRead(a.title,a.id)}</b><small class="fade" data-live="${liveMark(a.id)}">${esc(agentText(a.id))}</small></span></button>`+helpersBox(a.id,icon)).join("")+
    (space==="host"?scopes.slice(1):[space]).map(s=>{
      const latest=store[s]?.pictures;
      if(space==="host"?!onDesk(s):!onShelf(s)||!latest&&!pages[s].gallery)return "";
      const route="pictures/"+s;
      const row=`<button class="room picture-room" aria-current="${current===route||current.startsWith(route+"/")}" data-go="${route}"><span class="portrait">${icon("image")}</span>
        <span class="fill"><span class="row"><b class="fade fill">${tr`${space==="host"?projects[s]+(english?" · ":" "):""}Picture review`}</b>${latest?.fresh?('<span class="fresh">'+tr`New`+"</span>"):""}${latest?.at?ago(latest.at):""}</span>
        <small class="fade">${latest?toRead(latest.title,s):tr`Pictures from the controller show up here`}</small></span></button>`;
      return space==="host"?`<div class="putaway" data-key="${s}" data-set="${latest.id}">${row}<button type="button" class="icon" data-away aria-label="${tr`Seen, put away the picture review of ${projects[s]}`}" title="${tr`Seen, put away. Swiping also works`}">${icon("close")}</button></div>`:row;
    }).join("")+
    pagesOf(space).map(l=>`<a class="room picture-room" href="${esc(l.url)}" target="_blank" rel="noopener noreferrer"><span class="portrait">${icon("layers")}</span>
      <span class="fill"><b class="fade">${esc(l.name)}</b><small class="fade">${tr`Opens in a new tab`}</small></span></a>`).join("");
  // An update keeps the place in a long list of helpers, and the focus.
  for(const [name,top] of down){const box=hosted.querySelector(`[data-aides="${name}"]`);if(box)box.scrollTop=top;}
  // The host's cards are plan pages, not running work. They stay in the plan tool and in search.
  const rows=query?all().filter(t=>filtered([t.id,projects[t.space],t.owner,t.title,t.delivery?.version,t.delivery?.batch,t.delivery?.path,t.summary,alsoCalled(t.summary,t.space),alsoCalled(t.title,t.space,query)])):space==="host"?[]:data?.rows||[];
  const folder=(t)=>Object.hasOwn(hidden,t.id)?"archives":t.state==="done"&&!pins.includes(t.id)?"finished":"";
  const item=t=>room(taskPath(t),t.title,(query?projects[t.space]+" · ":"")+t.id+" · "+label(t),t.owner,t.at,t.space===space&&pins.includes(t.id),false,t.state==="active"&&label(t)===tr`Running`?"working":"",t.space);
  const waiting=t=>query||pins.includes(t.id)||t.decision?"":t.held||t.state==="paused"?"paused":["review","queued"].includes(t.state)?t.state:t.state==="active"&&!t.startedAt?"registered":"";
  const open=rows.filter(t=>query||!folder(t));
  const recent=open.filter(t=>!waiting(t)).sort((a,b)=>query?b.at-a.at:Number(pins.includes(b.id))-Number(pins.includes(a.id)));
  const active=open.filter(t=>t.state==="active"&&!t.held&&t.startedAt).length;
  const before=list.scrollTop;
  const shortcuts=(query?scopes:[space]).map(s=>Object.entries(tools[s]).filter(([k,name])=>query?filtered([name,projects[s]]):data?.prefs.tools.includes(k))
    .map(([k,name])=>jump(toolPath(s,k),icon("layers")+(query?projects[s]+" · ":"")+name,"side-action")).join("")).join("");
  const local=[...temps.values()].filter(t=>t.space===space&&!t.archived&&filtered([t.title,t.model]));
  if(!query)seat([...local.map(t=>[t.model,"consult/"+space+"/"+t.id]),...recent.map(t=>[t.owner,taskPath(t)])],rows.filter(t=>!recent.includes(t)).map(t=>[t.owner,taskPath(t)]),space);
  // Folded groups sit behind one line. Nothing below the controller needs attention by default.
  const folders=[["registered",tr`not started`],["review",tr`In review`],["queued",tr`Queued`],["paused",tr`Paused`]].map(([key,name])=>[key,name,open.filter(t=>waiting(t)===key)]).filter(g=>g[2].length);
  const settled=rows.filter(t=>folder(t)).length+[...temps.values()].filter(t=>t.space===space&&t.archived).length;
  const others=folders.reduce((sum,g)=>sum+g[2].length,0)+settled;
  const shown=!!query||unfolded.has("tasks"),deep=!query&&shown&&unfolded.has("more");
  const line=(key,name,count,on,cls="")=>`<button class="side-action folder ${cls}" data-fold="${key}" aria-expanded="${on}">${icon(key==="tasks"?"list":"layers")}${name}<span class="push">${count}</span>${icon(on?"down":"right")}</button>`;
  function groupSection(g){
    const expanded=unfolded.has(space+"group");
    const heading=line("group",tr`Group`,g.at?ago(g.at):"",expanded);
    if(!expanded)return heading;
    if(g.error)return heading+'<p class="pending-note">'+(g.error==="private"?tr`This repository is private or missing.`:g.error==="loading"?tr`Loading`:tr`Cannot be read right now`)+"</p>";
    if(!g.rows.length)return heading+'<p class="pending-note">'+tr`No open issues or pull requests`+"</p>";
    const checks={failed:tr`Checks failed`,passed:tr`Checks passed`,pending:tr`Checks pending`,none:tr`No checks`,unknown:tr`Checks unknown`};
    return heading+g.rows.map(r=>{
      const facts=[r.mine&&tr`Waiting for you`,r.draft&&tr`Draft`,checks[r.checks],
        r.names.length?(r.checks?tr`In review`+" · ":"")+r.names.map(esc).join(", "):!r.checks&&tr`Unassigned`,
        data.at-r.at>3*86400&&tr`Over 3 days`,ago(r.at)];
      return `<a class="room" href="${esc(r.url)}" target="_blank" rel="noopener noreferrer"><span class="fill">
        <b class="fade">${r.checks?tr`Pull request`:tr`Tasks`} #${r.number} · <bdi>${esc(r.title)}</bdi></b><small>${facts.filter(Boolean).join(" · ")}</small></span></a>`;
    }).join("");
  }
  const notes=(offline[space]?`<p class="gold">${tr`Task board disconnected`} · ${tr`last read ${when(data?.at)}`}</p>`:"")+
    (data?.pending||[]).map(r=>`<p class="pending-note">${esc([r.id,r.requestedModel].filter(Boolean).join(" · "))} · ${r.delivery==="sent"?(tr`Sent`+" · "+tr`to be logged`):tr`May not have arrived`}</p>`).join("");
  const consults=local.map(t=>room("consult/"+space+"/"+t.id,t.title,t.model+" · "+t.status,t.model,t.updated)).join("");
  // The search also finds the chats of every workspace.
  const talk=(id,title,more="")=>filtered([title,agentFor(id),more])?room(chatPath(id),title,agents.has(id)?agentText(id):hubText(id),agentFor(id)):"";
  const talks=query?[...scopes.map(s=>talk(s,tr`${projects[s]} controller`)),...[...agents.values()].map(a=>talk(a.id,projects[a.parent]+" · "+titleOf(a),a.title+" "+a.about))].filter(Boolean):[];
  const hits=talks.length+shortcuts.split("data-go=").length-1+recent.length+local.length;
  const missing=query&&scopes.some(s=>!store[s]&&!offline[s]);
  const none=missing?tr`Loading`:scopes.some(s=>offline[s])?tr`Task board disconnected`:tr`Nothing found`;
  fill(list,(query?'<div class="cap">'+(hits?tr`Search results`+" · "+hits:none)+"</div>"+talks.join("")+shortcuts+consults+recent.map(item).join(""):
    shortcuts+consults+(data?.group?groupSection(data.group):"")+(space==="host"&&!others&&!local.length?"":line("tasks",tr`Tasks`,data||offline[space]?(active?tr`${active} in progress`:tr`None in progress`):tr`Loading`,shown,"task-box")+
      (shown?notes+recent.map(item).join("")+(others?line("more",tr`Other tasks`,others,deep):"")+
        (deep?folders.map(([key,name,group])=>line(key,name,group.length,unfolded.has(space+key),"deep")+(unfolded.has(space+key)?group.map(item).join(""):"")).join("")+'<button class="side-action" id="organize">'+icon("settings")+tr`Tidy-up settings`+"</button>":""):""))+
    (query?"":[["files",tr`Files`,"page"],["mcp",tr`MCP tools`,"layers"]].filter(([k])=>space!=="host"||!data?.prefs.tools.includes(k)).map(([k,name,sign])=>jump(space==="host"?k:k+"/"+space,icon(sign)+name,"side-action")).join(""))));
  for(const b of list.querySelectorAll("[data-fold]"))b.onclick=()=>{
    const key=["tasks","more"].includes(b.dataset.fold)?b.dataset.fold:space+b.dataset.fold;
    unfolded.has(key)?unfolded.delete(key):unfolded.add(key);
    if(key==="tasks")try{localStorage.setItem(HUB+"-tasks",unfolded.has(key)?"open":"shut");}catch{/* Private window. */}
    rail();
  };
  list.scrollTop=before;
  shelves.hidden=!deep;
  const shelf=(id,listId,title)=>{
    const group=rows.filter(t=>!query&&folder(t)===id);
    const old=$("#"+id)?.getAttribute("aria-expanded")==="true";
    const archived=id==="archives"?[...temps.values()].filter(t=>t.space===space&&t.archived):[];
    return `<button class="side-action folder" id="${id}" aria-expanded="${old}" aria-controls="${listId}">${icon(id==="finished"?"check":"archive")}${title}<span class="push">${group.length+archived.length}</span>${icon(old?"down":"right")}</button>
     <div id="${listId}" ${old?"":"hidden"}>${old?archived.map(t=>room("consult/"+space+"/"+t.id,t.title,t.model+" · "+t.status,t.model,t.updated)).join("")+group.map(item).join(""):""}</div>`;
  };
  const scroll=[$("#doneList")?.scrollTop||0,$("#archiveList")?.scrollTop||0];
  fill(shelves,shelf("finished","doneList",tr`Recently finished`)+shelf("archives","archiveList",tr`Archived`));
  $("#doneList").scrollTop=scroll[0];$("#archiveList").scrollTop=scroll[1];
  for(const b of shelves.querySelectorAll(".folder"))b.onclick=()=>{b.setAttribute("aria-expanded",b.getAttribute("aria-expanded")!=="true");rail();};
  if($("#organize"))$("#organize").onclick=settings;
  const latest=space==="host"?scopes.slice(1).find(onDesk):onShelf(space)&&(store[space]?.pictures||pages[space].gallery)&&space;
  const tab=(act,name,body,on)=>`<button type="button" ${act} aria-label="${name}" title="${name}"${on?' aria-current="true"':""}>${body}</button>`;
  fill(strip,tab(`data-go="${chatPath(space)}"`,tr`${projects[space]} controller`,chatFace(space),current===chatPath(space))+
    agentsOf(space).map(a=>tab(`data-go="${chatPath(a.id)}"`,esc(titleOf(a)),agentFace(a),current===chatPath(a.id))).join("")+
    (helping(space)?tab('data-strip="helpers"',tr`Agents helping now`+" · "+helping(space),icon("agent")+`<small>${helping(space)}</small>`):"")+
    (latest?tab(`data-go="pictures/${latest}"`,tr`Picture review`,icon("image")+(store[latest]?.pictures?.fresh?'<i class="dot"></i>':""),current.startsWith("pictures/")):"")+
    pagesOf(space).map(l=>`<a href="${esc(l.url)}" target="_blank" rel="noopener noreferrer" aria-label="${esc(l.name)}" title="${esc(l.name)}">${icon("layers")}</a>`).join("")+
    (space==="host"?"":tab('data-strip="tasks"',tr`Tasks`+" · "+(active?tr`${active} in progress`:tr`None in progress`),icon("list")+`<small>${active||""}</small>`))+
    tab('data-strip="search"',tr`Search`+" · Ctrl K",icon("search"))+tab('data-strip="settings"',tr`Settings`,icon("settings")));
  for(const b of strip.querySelectorAll("[data-strip]"))b.onclick=()=>{
    if(b.dataset.strip==="settings"){settings();return;}
    keep(false);
    if(b.dataset.strip==="search")search(true);
    else if(b.dataset.strip==="helpers"){showHelpers(space);rail();$("#hosted [data-helpers]")?.focus();}
    else{
      unfolded.add("tasks");
      if(!$(".find").hidden||$("#find").value)search(false);
      rail();$("#list [data-fold='tasks']")?.focus();
    }
  };
  if(held&&!held[0].hidden&&(held[0]!==strip||main.classList.contains("noList"))){
    const same=[...held[0].querySelectorAll("button")].filter(b=>focusKey(b)===held[1]);
    (same[held[2]]||same[0])?.focus({preventScroll:true});
  }
  document.body.dataset.space=space;
  switcher.show(space);
}
function settings(){
  const s=space,p=store[s]?.prefs,chatId=current.startsWith("chat/")?current.slice(5):s;
  modal(projects[s]+" · "+tr`Settings`,`<div id="settings">${Object.entries(tools[s]).map(([key,name])=>`<div class="row">${jump(toolPath(s,key),name,"fill option")}<button type="button" class="icon" aria-label="${esc(tr`${tr`Pin tool`}: ${name}`)}" title="${esc(tr`${tr`Pin tool`}: ${name}`)}" aria-pressed="${!!p?.tools.includes(key)}" data-tool="${key}">${icon("pin")}</button></div>`).join("")}${s==="host"?"":jump("files/"+s,tr`Files`,"option")+jump("mcp/"+s,tr`MCP tools`,"option")+jump("accounts",tr`AI accounts`,"option")}
  <h2>${tr`Tidy up finished chats`}</h2>
  <small>${tr`Only the order changes. Pinned, paused, undecided and unsigned tasks stay put. Tidying closes this project’s idle quick questions. Undo does not restart helpers.`}</small>
  <select id="frequency" aria-label="${tr`Tidy up finished chats`}">${[24,12,0].map(n=>opt(n,n?tr`Archive ${n} hours after finishing`:tr`By hand`,p?.frequency===n)).join("")}</select>
  <small id="lastTidied">${tr`Last tidied`} · ${when(p?.last)}</small><div class="row"><button type="button" class="soft" id="tidyNow">${tr`Tidy up now`}</button>
  <button type="button" id="restore" ${Object.keys(p?.undo||{}).length?"":"disabled"}>${tr`Undo last tidy-up`}</button></div></div>`);
  const root=$("#settings");
  let ownNode=own?own():null;
  root.prepend(languagePanel(),...ownNode?[ownNode]:[],looksPanel(s,projects[s],{id:chatId,title:agents.has(chatId)?titleOf(agents.get(chatId)):tr`${projects[chatId]} controller`,who:avatar(agentFor(chatId))}),floating.settings(),...s==="host"?[pluginsPanel(settle,()=>{try{sessionStorage.setItem(REOPEN,"plugins");}catch{/* The settings stay closed. */}location.reload();})]:[],...devicesRow(),...s==="host"?cloudRow():[],...desktopRow());
  const paint=(ok=true)=>{
    if(!root.isConnected)return;
    if(ok)$("#problem").textContent="";
    const next=store[s]?.prefs;
    for(const b of root.querySelectorAll("[data-tool]"))b.setAttribute("aria-pressed",String(!!next?.tools.includes(b.dataset.tool)));
    if(next?.frequency!==undefined)root.querySelector("#frequency").value=String(next.frequency);
    root.querySelector("#lastTidied").textContent=tr`Last tidied`+" · "+when(next?.last);
    root.querySelector("#restore").disabled=!Object.keys(next?.undo||{}).length;
  };
  const syncOwn=()=>{
    if(!root.isConnected||!sheet.open||!ownNode||!own)return;
    const next=own();
    ownNode.replaceWith(next);
    ownNode=next;
  };
  root.querySelectorAll("[data-tool]").forEach(b=>b.onclick=guarded(async()=>{await prefs(s,"tool",b.dataset.tool);paint();}));
  root.querySelector("#frequency").onchange=guarded(async e=>{try{await prefs(s,"frequency",Number(e.target.value));paint();}catch(err){paint(false);throw err;}});
  root.querySelector("#restore").onclick=guarded(async()=>{await prefs(s,"undo",null);paint();syncOwn();},()=>root.querySelector("#tidyNow"));
  root.querySelector("#tidyNow").onclick=guarded(async()=>{
    await prefs(s,"organize",[]);
    paint();
    try{
      const idle=[...temps.values()].filter(t=>t.space===s&&!t.archived&&!t.busy&&!t.uncertain);
      for(const t of idle)await release(t);
    }finally{syncOwn();}
    if(current.startsWith("consult/"))route();
  });
}

// Both languages under their own names. The page loads again in the other one and shows the settings again.
const REOPEN=HUB+"-settings";
function languagePanel(){
  const root=document.createElement("section");
  root.id="language";
  root.innerHTML=`<div class="look-tabs" role="group" aria-label="${tr`Language`}">${[["zh","中文","zh-CN"],["en","English","en"]].map(([id,name,lang])=>
    `<button type="button" data-language="${id}" lang="${lang}" aria-pressed="${id===language}">${name}</button>`).join("")}</div>`;
  root.onclick=guarded(async e=>{
    const chosen=e.target.dataset.language;
    if(!chosen||chosen===language||!await settle(tr`Switch the language`))return;
    try{localStorage.setItem(HUB+"-language",chosen);sessionStorage.setItem(REOPEN,"1");}catch{toast(tr`This browser does not let pages remember a choice, so the language cannot be switched.`);return;}
    location.reload();
  });
  return root;
}
// What belongs to the open task or consultation alone. The settings show it first.
let own=null;
// The first line of a brief. Its label is a word of the page.
const opening=brief=>brief.split("\n")[0].split("\t").map((part,i)=>i?part:say(part)).join("\u2003");
function topic(title,meta,brief,who="Codex",menu=null){
  own=menu;
  document.body.dataset.model=avatar(who)||"";
  heading=title+" · "+brand;tabTitle();
  $("#topic").innerHTML=`${current.startsWith("chat/")?chatFace(current.slice(5)):face(who,card||current.startsWith("consult/")?current:"")}<div class="topic-name fill"><h1 class="fade">${esc(title)}</h1><div class="meta"><span class="fade">${esc(meta)}</span></div></div>
    <div class="mini-wrap"><button id="details" aria-expanded="${pinned}"><span>${tr`Brief`}</span><span class="mini-version fade">${esc(say(card?.delivery?.version)||projects[space])}</span>${icon("down")}<span class="mini-next fade">${toRead(say(card?.next)||opening(brief),space)}</span></button></div>`;
  if(card)whenShown($("#topic h1"),title,card.space,text=>{const h=$("#topic h1");h.classList.add("long");h.textContent=h.title=text;},{item:taskPath(card)});
  dispose($("#brief"));
  const rows=brief.split("\n").map(r=>r.split("\t"));
  $("#brief").innerHTML=`<section>${rows.every(r=>r[1])?`<dl>${rows.map(([name,...rest])=>`<dt>${esc(say(name))}</dt><dd>${toRead(say(rest.join(" ")),space)}</dd>`).join("")}</dl>`:`<p>${brief.split("\n").map(line=>toRead(line,space)).join("\n")}</p>`}</section>`+jump(chatPath(space),tr`Back to the controller`)+jump("briefing",tr`Reports`);
  $("#details").onclick=()=>briefPanel($("#miniPanel").hidden);
  briefPanel(pinned);
}
// Everywhere but on a task, the panel holds the brief of the workspace.
const briefs={};
let briefRead=0;
async function panelBrief(s){
  const here=current;
  try{
    if(!briefs[s]||Date.now()-briefs[s].at>60000){
      const read=++briefRead,result=await briefCard(s);
      if(briefs[s]?.read>read)return;
      briefs[s]={...result,read,at:Date.now()};
    }
    if(current!==here||space!==s||card)return;
    const {data,html}=briefs[s];
    dispose($("#brief"));$("#brief").innerHTML=html();renew($("#brief"));
    const next=$("#details .mini-next");
    whenShown(next,starter(data.lines.next||data.lines.now)||freshly(data,age),s,text=>{next.textContent=text;});
  }catch{/* The note from the task board stays. */}
}
function briefPanel(visible){
  const box=$("#miniPanel"),back=!visible&&!box.hidden&&box.contains(document.activeElement);
  if(!visible)pinned=false;
  box.hidden=!visible;
  box.classList.toggle("pinned",pinned);
  $("#pin").hidden=false;
  $("#pin").setAttribute("aria-pressed",pinned);
  $("#thread").classList.toggle("hasPin",pinned);
  $("#details")?.setAttribute("aria-expanded",visible);
  if(back)$("#details")?.focus();
}
function thumb(t){
  const d=t.delivery;
  return d&&!t.conflict?`<span class="thumb" data-thumb="${esc(t.space+"/"+t.id+"/"+d.pin)}">${tr`Thumbnail`}</span>`:"";
}
function overview(s,kind,query=""){
  const rows=all().filter(t=>(!s||t.space===s)&&(kind!=="review"||t.delivery)&&
    [t.id,t.title,t.owner,who(t.owner),t.delivery?.version,t.delivery?.batch,t.state,label(t),t.summary,...[t.title,t.summary,t.next].map(text=>alsoCalled(text,t.space))].join(" ").toLowerCase().includes(query.toLowerCase()));
  const group=new Set();
  return rows.map(t=>{
    if(kind==="review"&&group.has(t.delivery.pin))return "";
    if(kind==="review")group.add(t.delivery.pin);
    return `<button class="u-row" data-go="${esc(taskPath(t)+(kind==="review"?"/"+t.delivery.pin:""))}">
    <div class="left"><small>${projects[t.space]} · ${esc(t.id)} · ${esc(t.owner?who(t.owner):tr`Not assigned`)} · ${label(t)}</small>
    <h3>${toRead(t.title,t.space)}</h3><p>${t.summary?toRead(t.summary,t.space):tr`No public progress yet`}</p>
    <small>${[t.decision&&tr`To decide: ${toRead(t.decision,t.space)}`,t.next&&tr`Next: ${toRead(t.next,t.space)}`,esc(t.delivery?.batch),esc(t.delivery?.version)].filter(Boolean).join(" · ")}</small>
    <div>${source(t.at)}</div></div>${thumb(t)}</button>`;
  }).join("")||empty(tr`No matching records`);
}
function management(s){
  const data=store[s];
  return `<section class="u-card"><h3>${projects[s]} · ${offline[s]?tr`Connection lost`:tr`Management log`}</h3>
    <small>${tr`last read ${source(data?.at)}`}</small>${(data?.management||[]).map(t=>`<p>${[esc(t.id),...[t.title,t.summary,t.next].filter(Boolean).map(text=>toRead(text,s))].filter(Boolean).join(" · ")}</p>${source(t.at)}`).join("")}</section>`;
}
const link=(path,uid)=>"collaboration/"+path+"/"+uid;
function eventPage(t,block,channel,first){
  let rows=[], page=first;
  const render=()=>{
    rows=[...page[channel],...rows];
    const earlier=page.remaining?`<button class="soft" data-earlier>${tr`Load earlier`} · ${tr`${page.remaining} more`}</button>`:"";
    const isEvent=channel==="events";
    const note=isEvent&&rows.length===24&&page.remaining?tr`Only the latest 24 are shown`:tr`${rows.length} shown`;
    block.innerHTML=`<h3>${isEvent?(tr`History`+" · "+tr`task activity`):tr`Public chat`}</h3>
      <small>${!isEvent&&!page.available?tr`The project has published no public chat. Only task activity is listed below.`:note}</small>&emsp;${earlier}`+
      rows.map(r=>isEvent?`<p class="u-event">${esc(r.by?who(r.by):tr`Project`)}&emsp;${esc(say(r.label))}&emsp;${source(r.at)}</p>`:
       `<article>${face(r.model,r.by||"")}<div><div class="by"><b>${esc(r.by&&who(r.by))}</b><small>${esc(r.role)} · ${esc(r.model||tr`model not reported`)}</small>${source(r.at)}</div>
        <p>${toRead(r.text,t.space,{item:taskPath(t)})}</p>${r.pin&&t.history.some(i=>i.pin===r.pin)?jump(taskPath(t)+"/"+r.pin,tr`See the delivery it refers to`):""}</div></article>`).join("");
    if(page.cursor)block.querySelector("[data-earlier]").onclick=guarded(async()=>{
      const path=isEvent?link(t.space,t.id):"ultra/"+t.space+"/"+t.id;
      page=await api(path+"/"+channel+"/"+page.cursor);
      render();
    });
  };
  render();
}
function receiptText(result){
  return result.id+" · "+tr`Message sent, to be logged by the project. The project’s confirmation counts.`;
}
// Open the controller's chat with one sentence in the input box, below a draft that is already there. The owner finishes and sends it.
async function propose(s,line){
  await go(chatPath(s));
  if(current===chatPath(s)&&!quote(s,line))toast(tr`The draft is too long or being sent. Send or shorten the one in the chat first.`);
}
function menu(title,html){
  const root=document.createElement("section");
  root.className="stack";
  root.innerHTML=`<h2>${esc(title)}</h2>`+html;
  return root;
}
function taskMenu(t){
  const data=store[t.space],p=data?.prefs;
  const hidden=p&&Object.hasOwn(p.hidden,t.id);
  const root=menu(tr`This task`+" · "+t.id,`<button class="option" id="pinTask">${p?.pins.includes(t.id)?tr`Unpin`:tr`Pin task`}</button>
    ${t.state==="done"?`<button class="option" id="move">${hidden?tr`Back to recently finished`:tr`Move to archive`}</button>`:""}
    ${t.space==="host"&&/^[1-9][0-9]{0,17}$/.test(t.id)?jump("plan/"+t.id,tr`Open the original plan`,"option"):""}
    <small>${tr`This only moves the task in the list. To archive it formally, the project has to check the current version and the independent sign-off.`}</small>`);
  root.querySelector("#pinTask").onclick=guarded(async()=>{await prefs(t.space,"pin",t.id);if(root.isConnected)sheet.close();});
  const move=root.querySelector("#move");
  if(move)move.onclick=guarded(async()=>{await prefs(t.space,hidden?"restore":"organize",hidden?t.id:[t.id]);if(root.isConnected)sheet.close();});
  return root;
}
function coordinate(t,action){
  const roles=store[t.space]?.members||{};
  const review=action==="review", hand=action==="handoff";
  const options=(roles[review?"reviewer":"executor"]||[]).filter(m=>review?!t.ineligible?.includes(m):![t.owner,t.reviewer].includes(m));
  const title={review:tr`Ask for an independent review`,handoff:tr`Hand over to someone else`,archive:tr`Ask for formal archiving`}[action];
  modal(title,`<form class="stack" id="coordinate"><p>${t.brief.split("\n").map(line=>toRead(line,t.space)).join("\n")}</p><small>${esc(t.delivery?.batch)} · ${esc(t.delivery?.pin)}</small>
   ${action==="archive"?"":`<label>${review?tr`Reviewer`:tr`Successor`}<select name="person" required>${opt("",tr`Please choose`)+options.map(m=>opt(m,who(m),m===t.reviewer)).join("")}</select></label>`}
   <small>${tr`Only sends the brief, references to deliveries and this request. No private chats are copied and nothing is signed for you.`}</small><button class="primary">${tr`Send: ${title}`}</button></form>`);
  $("#coordinate").onsubmit=guarded(async e=>{
    e.preventDefault();
    const form=e.currentTarget,fields={id:t.id,action,revision:t.revision};
    if(!hand)fields.pin=t.delivery.pin;
    if(review||hand)fields[review?"reviewer":"executor"]=form.elements.person.value;
    const result=await submit(t.space,fields);
    if(form.isConnected)sheet.close();
    toast(receiptText(result));await load(t.space);
  });
}
function taskDetail(t,historyPage,pin){
  t.startedAt=store[t.space]?.rows.find(row=>row.id===t.id)?.startedAt;
  t.acceptedAt=store[t.space]?.rows.find(row=>row.id===t.id)?.acceptedAt;
  card=t;
  topic(t.title,t.id+" · "+label(t)+" · "+(t.owner?who(t.owner):tr`Not assigned`),t.brief+"\n"+tr`Due\t${t.due?when(t.due):tr`not set`}`+"\n"+tr`By\t${t.owner?who(t.owner):tr`Not assigned`}`+"\n"+tr`Reviewer\t${t.reviewer?who(t.reviewer):tr`not set`}`,t.owner,()=>taskMenu(t));
  const roles=store[t.space]?.members?.executor||[];
  const locked=t.held||t.state==="paused"||t.state==="done";
  const canReview=!locked&&t.state==="review"&&t.delivery&&!t.delivery.retired&&!t.conflict;
  const msgKey=taskPath(t);
  const formDraft=draft.get(msgKey)||read(msgKey)||{text:"",recipient:"",action:"message"};
  draft.set(msgKey,formDraft);
  const receipts=t.receipts||[];
  const buttons=`<div class="row wrap">
     ${canReview?('<button class="soft" id="review">'+tr`@reviewer check this version`+'</button><button id="revise">'+tr`Send back`+"</button>"):""}
     ${canReview&&t.review?.verdict==="pass"&&!t.decision?('<button class="soft" id="formal">'+tr`Ask to archive`+"</button>"):""}
     ${locked?"":('<button class="soft" id="handoff">'+tr`Hand over to someone else`+"</button>")}${Object.entries(named(pages[t.space].task)).map(([key,name])=>jump(toolPath(t.space,key),name)).join("")}${sayThis(t.space,tr`Task “${t.id} · ${t.title}”: `)}</div>`;
  const history=t.history.slice().reverse().map(d=>`<button class="work" data-open="${d.pin}">${thumb({...t,delivery:d,conflict:d.conflict})}
     <span class="caption">${esc(d.batch)} · ${esc(d.version)} ${d.conflict?tr`conflicting evidence`:d.retired?tr`older version`:""}</span></button>`).join("");
  const said=text=>toRead(text,t.space,{item:taskPath(t)}),summary=t.summary?said(t.summary):tr`No public progress yet`;
  view.innerHTML=`<div class="stream"><div id="flow">
   <h3>${tr`Logged by the project`} · ${esc(t.id)}${other(taskPath(t))}</h3>
   ${t.requestedModel?`<small>${tr`New worker requested`} · ${tr`${esc(t.requestedModel)}. The project’s confirmation shows the model that really runs.`}</small>`:""}<p>${summary}</p>
   <small>${t.acceptedAt?tr`Accepted ${when(t.acceptedAt)}`:tr`No sign it was accepted`} · ${t.startedAt?tr`Started ${when(t.startedAt)}`:tr`No sign it was started`}</small>
   ${t.depends?.length?`<p>${tr`Depends on ${esc(t.depends.join(tr`, `))}`}</p>`:""}
   <p>${tr`Next step: ${t.next?said(t.next):tr`waiting for the project`}`}</p>
   ${t.decision?`<div class="gold">${tr`Needs your decision`} · ${said(t.decision)} ${locked?"":('<button class="soft" id="choose">'+tr`Write your decision`+"</button>")}</div>`:""}
   ${t.review?`<p>${tr`Independent review`} · ${esc(t.review.reviewer==="Art director"?say(t.review.reviewer):who(t.review.reviewer))} · ${esc(t.review.verdict)}</p>`:""}${buttons}
   <div class="u-grid">${history}</div>
   <section id="public"></section><section id="events"></section>
   ${receipts.length?("<h3>"+(receipts.length<100?tr`Sent requests`:tr`Recent requests (up to 100)`)+"</h3>"):""}${receipts.map(r=>`<small>${esc(r.action)} · ${r.delivery==="sent"?tr`Sent`:tr`To be checked`} · ${esc(r.request)}</small>`).join("<br>")}
   </div></div>${locked?"":`<div id="dock"><div id="context" class="row"></div>
    <form id="compose"><button type="button" id="plus" title="${tr`Choose a worker`}">${icon("plus")}</button>
    <select id="target" aria-label="${tr`Send to`}">${opt("",tr`No one named`)+roles.map(m=>opt(m,who(m))).join("")}</select>
    <textarea id="draft" rows="1" maxlength="2000" required aria-label="${tr`Task message`}" placeholder="${tr`Ask the controller to log a public message…`}"></textarea>
    <span class="c-tongue"></span><button class="primary" id="send" aria-label="${tr`Send`}">${icon("up")}</button></form><div class="c-under"><small role="status"></small><button type="button" class="soft c-swap" hidden></button></div><div id="receipt"></div></div>`}`;
  eventPage(t,$("#events"),"events",t);eventPage(t,$("#public"),"messages",historyPage);
  const open=key=>viewer(t,key,post,canReview?()=>coordinate(t,"review"):null);
  if(t.delivery){
    $("#brief").insertAdjacentHTML("afterbegin",'<button class="brief-art">'+thumb(t)+"<span>"+tr`See this version’s delivery`+"</span></button>");
    $("#brief .brief-art").onclick=()=>open(t.delivery.pin);
    thumbnails($("#brief"),post);
  }
  for(const b of view.querySelectorAll("[data-open]"))b.onclick=()=>open(b.dataset.open);
  if(pin&&t.history.some(d=>d.pin===pin||d.batch===pin))open(t.history.find(d=>d.pin===pin||d.batch===pin).pin);
  else if(pin)toast(tr`That version is not part of this task. The one that can be checked is shown`);
  thumbnails(view,post);
  if(locked)return;
  $("#handoff").onclick=()=>coordinate(t,"handoff");
  if($("#review"))$("#review").onclick=()=>coordinate(t,"review");
  if($("#formal"))$("#formal").onclick=()=>coordinate(t,"archive");
  const text=$("#draft"),recipient=$("#target"),ctx=$("#context");
  const stay=()=>{if(text.isConnected)write(msgKey,formDraft.text.trim()?formDraft:null);};
  const mode=action=>{
    formDraft.action=action;stay();
    recipient.disabled=action!=="message";
    ctx.textContent={decision:tr`Only records your choice. It replaces no approval or signature`,revise:tr`Send back`+" · "+t.delivery?.version,message:tr`To this project’s controller`+" · "+tr`to be logged by the project`}[action];
    if(action!=="message"){const cancel=document.createElement("button");cancel.textContent=tr`Cancel`;cancel.onclick=()=>mode("message");ctx.append(cancel);}
  };
  text.addEventListener("task-sent",()=>mode("message"));
  text.value=formDraft.text;
  sendKeys(text);
  const own=ownWords(t.space,text,formDraft,()=>stay());
  recipient.value=formDraft.recipient;mode(formDraft.action);
  text.oninput=()=>{
    if(!text.isConnected)return;
    formDraft.text=text.value;
    const name=formDraft.action==="message"&&text.value.match(/^@([a-zA-Z0-9:_-]+)(?:\s|$)/)?.[1];
    if(name&&roles.includes(name)){recipient.value=name;formDraft.recipient=name;}
    stay();
  };
  recipient.onchange=()=>{formDraft.recipient=recipient.value;stay();};
  $("#plus").onclick=()=>{recipient.focus();if(!recipient.disabled)recipient.showPicker?.();};
  if($("#choose"))$("#choose").onclick=()=>{mode("decision");text.focus();};
  if($("#revise"))$("#revise").onclick=()=>{mode("revise");text.focus();};
  $("#compose").onsubmit=guarded(async e=>{
    e.preventDefault();
    const action=formDraft.action;
    await own.ready();
    if(!text.isConnected||formDraft.action!==action)return;
    const sent=JSON.stringify(formDraft),to=action==="message"?recipient.value:"",said=own.said();
    const original=said||text.value;
    // The task may have been reopened and edited during submission or before the toast was used.
    function clearSent(){
      if(draft.get(msgKey)!==formDraft||JSON.stringify(formDraft)!==sent)return;
      const field=text.isConnected?text:card&&taskPath(card)===msgKey?$("#draft"):null;
      if(field){
        field.value="";
        field.dispatchEvent(new Event("input"));
        field.dispatchEvent(new Event("task-sent"));
      }else draft.delete(msgKey);
      forget(msgKey);
    }
    const r=await submit(t.space,{action,id:t.id,revision:t.revision,message:own.words(),said,recipient:to}).catch(err=>{
      if(!err.busy||action!=="message")throw err;
      // The chat of a busy controller takes words at any time. It gets the owner's own ones and turns them into English itself.
      toast(tr`The controller is busy, so nothing can be sent from the task page now. Its chat takes words at any time.`,()=>{
        if(!quote(t.space,tr`Task “${t.id} · ${t.title}”: `+(to?"@"+to+" ":"")+original,true)){toast(tr`The draft is too long or being sent. Send or shorten the one in the mini chat first.`);return;}
        clearSent();
      },tr`Put in controller chat`,30000);
    });
    if(!r)return;
    clearSent();
    if(text.isConnected)$("#receipt").textContent=receiptText(r);
    await load(t.space);
  });
}

// The switch and the way back to the owner's own words, for the field at the foot of a task or a consultation. `draft` keeps them.
function ownWords(s,text,draft,changed,quick=false){
  const under=$(".c-under");
  $(".c-tongue").replaceWith(...promptSwitch(s));
  const own=tongue({text,swap:under.querySelector(".c-swap"),kept:draft.tongue,changed,hint:words=>{under.querySelector("small").textContent=words;},...gate(s,s,quick)});
  draft.tongue=own.kept;
  return own;
}
async function chooseAgent(){
  const s=space;
  modal(tr`New agent`,`<small>${tr`Checking current subscriptions and models…`}</small>`);
  const loading=panel.firstChild;
  const [catalog]=await Promise.all([post(s,{op:"models"},"consult",patience(12000)).catch(err=>({away:err.away})),checkProviders(),gathered]);
  if(!sheet.open||panel.firstChild!==loading||s!==space)return;
  const models=catalog?.models||[];
  // A project that only Claude may read has no quick consult, which another maker answers.
  modal(tr`New agent`,(catalog?.private?"":"<h3>"+tr`Quick question`+"</h3>"+models.map(m=>`<button class="option" data-model="${esc(m)}">${face(m)}<b>${esc(m)}</b></button>`).join("")+(models.length?`<p>${tr`A helper starts when you send your first message and stops after ${Math.round(catalog.timeout/60)} idle minutes or on archive. Refresh keeps only the ID, model, time, status and draft. The chat stays on this page.`}</p>`:
     empty(catalog?.away?tr`The server is not answering.`:tr`No model is confirmed for quick questions on this subscription. No helper started.`)))+"<h3>"+tr`Ask the ${projects[s]} controller for a new worker`+"</h3>\n    <small>"+tr`This takes you to the controller’s chat with the first words already in the box. Add the task and send it. The controller sees it only then.`+"</small>"+["claude","neon","codex"].map(id=>[id,makers[id]]).map(([key,name])=>`<button class="option" data-worker="${name}">${face(name)}<b>${name}</b>
        <small>${esc(say(providerState(key).state))} · ${providerState(key).login==="ready"?tr`Ask the controller to check the model`:tr`Waiting for a check. No work before that`}</small></button>`).join(""));
  panel.querySelectorAll("[data-worker]").forEach(b=>b.onclick=()=>propose(s,tr`Please open a new ${b.dataset.worker} worker for this task: `));
  panel.querySelectorAll("[data-model]").forEach(b=>b.onclick=()=>askNew(s,b.dataset.model));
}
function askNew(s,model,from){
  const id=uid();
  temps.set(id,{id,space:s,model,title:tr`New question`,messages:[],...unasked(s,from),status:tr`No helper started`});
  stayAsked(temps.get(id));
  go("consult/"+s+"/"+id);
}
// The same keys send here as in the chats.
const sendKeys=text=>text.addEventListener("keydown",e=>{if(e.key==="Enter"&&(e.ctrlKey||e.metaKey)&&!e.isComposing){e.preventDefault();if(text.form.requestSubmit)text.form.requestSubmit();else text.form.querySelector("#send").click();}});
// Unsent words of a consultation stay in this browser like every draft, and those on their way until the answer is here.
const askedAt=t=>"consult/"+t.space+"/"+t.id;
function stayAsked(t){
  const parts=[t.sending,{text:t.draft,tongue:t.tongue}].filter(p=>p?.text.trim());
  write(askedAt(t),parts.length?{text:parts.map(p=>p.text).join("\n\n"),tongue:{pairs:parts.flatMap(p=>p.tongue?.pairs||[]),
    own:Math.max(...parts.map(p=>p.tongue?.own||0)),failed:""}}:null);
}
// A consultation that never began or has ended has no field any more. The next new one gets its words.
function unasked(s,from){
  const start="consult/"+s+"/",found=written(start).find(([place])=>{
    if(from)return place===askedAt(from);
    const t=temps.get(place.slice(start.length));
    return !t||t.closed;
  });
  if(!found)return {draft:""};
  const previous=temps.get(found[0].slice(start.length));
  if(previous)previous.sending=null;
  write(found[0],null);
  return {draft:found[1].text,tongue:found[1].tongue};
}
async function release(t){
  if(t.busy||t.uncertain)throw new Error(tr`A chat that is busy or needs checking cannot be closed`);
  if(t.started){
    const state=await post(t.space,{op:"release",room:t.id},"consult");
    if(state.state!=="closed")throw new Error(tr`Not confirmed as ended`);
  }
  t.archived=t.closed=true;t.status=t.started?tr`Ended`:tr`No helper started`;t.updated=serverNow()/1000;rail();
}
function consult(t){
  if(!t||t.space!==space)throw new Error(tr`This quick question is no longer on this page.`);
  topic(t.title,t.model+" · "+t.status,tr`Read-only question. The text stays on this page, and the controller cannot see it.`,t.model,()=>{
    const root=menu(tr`This question`+" · "+t.id.slice(0,8),`<small>${esc(t.model)} · ${esc(t.status)} · ${when(t.updated)}</small>
      <button class="option" id="archiveTemp">${t.archived?tr`Put back into the list`:tr`Archive and end`}</button>
      <button class="option" id="exportTemp">${tr`Export details (no text)`}</button>`);
    root.querySelector("#exportTemp").onclick=()=>{
      const summary={id:t.id,model:t.model,workspace:t.space,created:t.created,updated:t.updated,status:t.status,archived:!!t.archived};
      const a=document.createElement("a"),url=URL.createObjectURL(new Blob([JSON.stringify(summary,null,2)],{type:"application/json"}));
      a.href=url;a.download="consult-"+t.id.slice(0,8)+".json";a.click();setTimeout(()=>URL.revokeObjectURL(url),500);
    };
    root.querySelector("#archiveTemp").onclick=guarded(async()=>{
      if(t.archived){
        if(t.started)await post(t.space,{op:"restore",room:t.id},"consult");
        t.archived=false;
      }else await release(t);
      if(root.isConnected)sheet.close();
      rail();
      if(current===askedAt(t))consult(t);
    });
    return root;
  });
  const thread=t.messages.map(m=>`<article>${face(m.sender,"consult/"+t.space+"/"+t.id)}<div><b>${esc(m.sender)}</b>${m.model?'<div class="rich"></div>':`<p>${esc(m.text)}</p>`}</div></article>`).join("");
  view.innerHTML=`<div class="stream"><div id="flow">${t.started?`<small>${tr`Question ${t.id.slice(0,8)}`} · ${when(t.created)} · ${esc(t.status)}</small>`:""}
   ${thread&&thread+(t.problem?`<p class="gold">${esc(t.problem)}</p>`:"")||empty(t.started?tr`Only this entry was kept. The text was not saved.`:tr`Send your first message to start the helper for this quick question.`)}</div></div>
   <div id="dock"><div id="actions" class="row">${!t.busy&&!t.closed?('<button class="soft" id="promote">'+tr`Give to the controller`+"</button>"):""}<small>${esc(t.status)} · ${tr`read-only question`}</small></div>
   ${t.closed?t.sending?`<button class="soft" id="askAgain">${tr`Ask this in a new one`}</button>`:"":`<form id="compose"><textarea required rows="1" id="draft" maxlength="4000" placeholder="${tr`Read-only question…`}">${esc(t.draft)}</textarea><span class="c-tongue"></span><button class="primary" id="send" ${t.busy?"disabled":""}>${tr`Send`}</button></form><div class="c-under"><small role="status"></small><button type="button" class="soft c-swap" hidden></button></div>`}</div>`;
  const answers=t.messages.filter(m=>m.model);
  view.querySelectorAll(".rich").forEach((box,i)=>{
    const item=askedAt(t)+"/"+i;
    whenShown(box,answers[i].text,t.space,words=>richText(box,words,[]),{item});
    box.insertAdjacentHTML("afterend",other(item));
  });
  $("#flow").scrollTop=$("#flow").scrollHeight;
  // Its words are kept with the other unsent ones, and a new one takes them.
  if($("#askAgain"))$("#askAgain").onclick=()=>askNew(t.space,t.model,t);
  if($("#promote"))$("#promote").onclick=()=>{
    const topic=(t.messages[0]?.text||t.draft).trim();
    if(topic)propose(t.space,tr`Please take care of this: ${topic}`);else go(chatPath(t.space));
  };
  const text=$("#draft");
  if(!text)return;
  sendKeys(text);
  const active=()=>$("#draft")===text;
  const own=ownWords(t.space,text,t,()=>{if(active())stayAsked(t);},true);
  text.oninput=()=>{if(active()){t.draft=text.value;stayAsked(t);}};
  $("#compose").onsubmit=guarded(async e=>{
    e.preventDefault();
    if(!t.draft.trim()||t.busy||t.closed)return;
    await own.ready();
    if(!active()||t.busy||t.closed)return;
    const started=!!t.started;
    t.busy=t.started=true;t.status=tr`Answering`;t.updated=serverNow()/1000;t.created||=t.updated;
    const message=own.words().trim(),mine=t.draft.trim();
    if(!t.messages.length)t.title=mine.split("\n")[0].slice(0,45);
    const request=t.request||=uid();
    t.messages.push({sender:tr`You`,text:mine});
    t.sending={text:mine,tongue:t.tongue};
    t.draft="";t.tongue=null;consult(t);rail();
    let sent=false;
    try{
      const {ticket}=await post(t.space,{op:"ticket"},"consult");
      sent=true;
      const reply=await post(t.space,{op:"ask",ticket,room:t.id,model:t.model,text:message,request},"consult");
      t.messages.push({sender:reply.model,text:reply.text,model:true});
      t.status=tr`Answered`;t.request=null;t.sending=null;
    }catch(err){
      const uncertain=sent&&(err.uncertain??![400,401,403].includes(err.status)),recorded=sent&&(err.recorded??uncertain);
      t.started=started||recorded;
      t.status=uncertain?tr`Result not confirmed`:started?tr`Answered`:tr`Not started`;t.problem=err.message;t.uncertain=uncertain;
      t.closed=true;
      // On its own page it stands below the question.
      if(current!==askedAt(t))toast(t.problem||t.status);
    }finally{
      t.busy=false;t.updated=serverNow()/1000;stayAsked(t);rail();
      if(current==="consult/"+t.space+"/"+t.id)consult(t);
    }
  });
}
const former=path=>scopes.find(s=>pages[s].old===path);
function normalize(){
  const [key,a,b]=location.hash.slice(1).split("/");
  if(key==="chat"||!key)return chatPath(scopes.includes(a)||agents.has(a)?a:"host");
  if(key==="quota")return "usage";
  // Addresses of the page of a project that this one has replaced.
  const old=former("/studio"),names=pages[old]?.names||{};
  if(key==="reviews"&&old){
    const hit=store[old]?.rows.find(t=>t.id===a||a&&[t.delivery?.batch,t.delivery?.version].includes(a));
    if(hit)return taskPath(hit)+(hit.delivery?"/"+hit.delivery.pin:"");
    return toolPath(old,"review")+(a&&/^[a-zA-Z0-9_-]{1,32}$/.test(a)?"/"+a:"");
  }
  if(Object.hasOwn(names,key))return toolPath(old,names[key]);
  if(key==="collaboration"&&scopes.includes(a))return b?"task/"+a+"/"+b:chatPath(a);
  if(scopes.includes(key))return a?"task/"+key+"/"+a+(b?"/"+b:""):chatPath(key);
  if(old&&Object.hasOwn(tools[old],key)&&location.pathname.startsWith("/studio"))return toolPath(old,key);
  return location.hash.slice(1);
}
// Only a marker goes in browser history. The last query stays in this tab.
let lastSearch;
function go(path,fromList=false){
  if(lastSearch&&history.state?.find===lastSearch.key&&!$("#find").value)lastSearch=undefined;
  if(fromList&&$("#find").value.trim()){
    if(location.hash!=="#"+path){
      lastSearch={key:uid(),query:$("#find").value,top:$("#list").scrollTop};
      history.replaceState({...history.state,find:lastSearch.key},"");
    }
    search(false);
  }
  if(sheet.open)sheet.close();
  if($("#decisions").open)$("#decisions").close();
  sidebar(false);
  if(location.hash!=="#"+path)history.pushState(null,"","#"+path);
  return route();
}
function decorateComposer(root,s){
  const form=root.querySelector(".composer");
  if(form.dataset.project)return;
  form.dataset.project=s;
  const agent=agents.get(s),choices=form.querySelector(".choices"),row=document.createElement("div");
  const mic=form.querySelector("#mic"),stop=form.querySelector(".stop"),send=form.querySelector("[type=submit]"),text=form.querySelector("textarea");
  mic.setAttribute("aria-label",tr`Voice input`);
  send.setAttribute("aria-label",tr`Send`);
  row.className="u-input";
  row.innerHTML=`<button class="moreTools" type="button" aria-label="${tr`Add files or pictures`}" title="${tr`Add files or pictures. Any format works, and you can also drag them in or paste`}">${icon("plus")}</button>
    <button class="receiver" type="button" aria-expanded="false" aria-label="${esc(tr`${agent?titleOf(agent):tr`${projects[s]} controller`}, open input options`)}" title="${esc(agent?titleOf(agent):tr`${projects[s]} controller`)} · ${tr`click to choose ${agent?.ai?tr`the picture size`:tr`the model, reasoning effort and picture size`}`}">${chatFace(s)}${icon("down")}</button>`;
  const extra=document.createElement("div");
  extra.className="extraTools";
  extra.hidden=true;
  extra.append(choices,form.querySelector(".compose-actions"));
  // Its model belongs to the project.
  if(agent?.ai)choices.remove();
  const options=row.querySelector(".receiver");
  options.onclick=()=>{
    extra.hidden=!extra.hidden;
    options.setAttribute("aria-expanded",!extra.hidden);
  };
  row.querySelector(".moreTools").onclick=()=>form.querySelector(".choose-image").click();
  text.rows=1;text.placeholder=tr`Send a message…`;
  const fit=()=>{
    // Measured beside the buttons first, so the layout never flips back and forth. The style sheet holds the limit.
    // Three lines at full width never fit there. Then the width stays, or a long text jumps away from where somebody types.
    text.style.height="auto";
    if(!row.classList.contains("long")||text.scrollHeight<70){
      row.classList.remove("long");
      if(text.scrollHeight>40)row.classList.add("long");
    }
    text.style.height=Math.max(36,text.scrollHeight)+"px";
    if(text.selectionStart===text.value.length)text.scrollTop=text.scrollHeight;
  };
  text.addEventListener("input",fit);
  row.append(text,...promptSwitch(s),mic,stop,send);
  form.prepend(extra);
  form.append(row);
  // A draft that was put in before the chat was on the screen gets its height once it is.
  let wide=0;
  new ResizeObserver(([{contentRect:{width}}])=>{if(width&&width!==wide)fit();wide=width;}).observe(form);
}
// Reload like the browser's own button, which a full screen or an installed window does not have.
// The first dashboard reply may already come from the next version.
let loaded=new URL(import.meta.url).pathname.match(/^[/]v[/]([a-f0-9]{12})[/]/)?.[1]||"",files="",tried="",touched=Date.now();
const talks=[...scopes,...agents.keys()],unsent=()=>talks.map(panelOf).filter(Boolean);
function blocked(word=tr`Refresh`){
  if(view.querySelector(".dc-mic[aria-pressed=true]")||unsent().some(root=>root.querySelector("#mic")?.getAttribute("aria-pressed")==="true"))return tr`Recording. Click the microphone to stop first.`;
  if(unsent().some(root=>root.querySelector(".composer textarea")?.readOnly))return tr`A message is being sent. Wait a moment, then ${lower(word)}.`;
  if(attachmentsBlock(replaced.size>0))return replaced.size?tr`Some attachments cannot be kept yet. Try again later or check the attachments before you ${lower(word)}.`:tr`There are attachments you have not sent. Send or remove them, then ${lower(word)}.`;
  return "";
}
// Unsent words are stored while they are written, see drafts.js. Not where the browser has no room for them.
function keepDrafts(){
  const safe=kept();
  if(!safe)toast(tr`This window cannot keep unsent text. Please send it before you refresh.`);
  return safe;
}
function reload(){if(keepDrafts())location.reload();}
// Before a refresh by hand, and before the Windows program restarts into its new version.
async function settle(word){
  const reason=blocked(word);
  if(reason){toast(reason);return false;}
  if([...temps.values()].some(t=>t.messages.length)&&!confirm(tr`Quick questions exist only on this page and are gone once you ${lower(word)}. Do you still want to ${lower(word)}?`))return false;
  if(editor&&!await editor.flush())return false;
  return keepDrafts();
}
async function reloadByHand(){if(await settle(tr`Refresh`))location.reload();}
// A queued send lives only in this page until the connection comes back.
const nothingLost=()=>!blocked()&&!unsent().some(root=>root.querySelector(".chat-back:not([hidden])"))&&!editor&&!$("dialog[open]")&&![...temps.values()].some(t=>t.messages.length);
// A new version of the page loads itself once the owner has paused and nothing can be lost. Somebody who reads also touches
// nothing for a while, so on a page for reading it waits until they go on to another one.
async function follow({build,code}){
  if(!build)return;
  loaded||=build;
  if(build===loaded)files||=code;
  if(build!==loaded&&code&&code===files&&tried!==build){
    tried=build;
    if(await grow().catch(()=>{tried="";}))loaded=build;
  }
  const old=build!==loaded,button=$("#refresh");
  button.classList.toggle("outdated",old);
  button.title=old?tr`New version available, click to update`:tr`Refresh`;
  if(old&&Date.now()-touched>45000&&!READING.test(current)&&nothingLost())reload();
}
for(const kind of ["keydown","pointerdown","wheel","touchmove"])addEventListener(kind,()=>{touched=Date.now();},{passive:true,capture:true});
// A keyboard on the screen, or one that listens, tells the page only about finished words. Whoever left the page has stopped writing.
let wrote=0;
for(const kind of ["input","compositionupdate"])addEventListener(kind,()=>{touched=wrote=Date.now();},{passive:true,capture:true});
document.addEventListener("visibilitychange",()=>{if(document.hidden)wrote=0;});
// A chat got a new session while this page was open, on a phone often for hours in a pocket. Its old page stays empty, so the page loads
// itself again: at once for whoever looks at that chat, elsewhere as for a new version. Once a minute at most, whatever the server says.
const replaced=new Set(),RENEWED=HUB+"-renewed";
let renewing=0;
function renewPage(){
  const here=replaced.has(current.replace(/^chat\//,""))&&current.startsWith("chat/");
  if(document.hidden||Date.now()-touched<(here?1500:45000)||Date.now()-wrote<20000||READING.test(current)||!nothingLost()||!kept())return;
  try{
    if(Date.now()-Number(sessionStorage.getItem(RENEWED))<60000)return;
    sessionStorage.setItem(RENEWED,Date.now());
  }catch{return;}  // Private window: the button in the chat does it.
  location.reload();
}
document.addEventListener("replaced",e=>{replaced.add(e.detail);renewPage();renewing||=setInterval(renewPage,1000);});
function prepare(s){
  const root=chat(s);
  if(!panelOf(s))return false;
  decorateComposer(root,s);
  return root;
}
const floating=startFloating({prepare,quote,go,toast,
  portrait:chatFace,wears:id=>picked(id,agents.get(id)?.ai||agentFor(id))});
// Add one line to a chat's draft without sending it. With now, the owner goes on speaking or typing behind it.
function quote(s,line,now){
  if(!panelOf(s))return false;
  const text=prepare(s).querySelector(".composer textarea");
  const append=(text.value&&!text.value.endsWith("\n")?"\n":"")+line;
  if(text.readOnly||text.value.length+append.length>text.maxLength)return false;
  // A running dictation puts the line between the words before and after it.
  if(text.dispatchEvent(new CustomEvent("quote",{detail:line,cancelable:true}))){
    text.value+=append;
    text.dispatchEvent(new Event("input"));
  }
  if(now)floating.talk(s);
  return true;
}
// English that comes from another field brings the owner's own words along.
function tellOwn(s,pairs){
  const field=tongueOf(chat(s).querySelector(".composer textarea"));
  for(const [own,words] of pairs||[])field.turned(own,words);
}
// The table of workspaces changes while the page is open. What is new in it joins in place. True when nothing else is different.
const bare=t=>JSON.stringify({...t,name:""});
async function grow(){
  const now=await import("./targets.js?"+Date.now());
  for(const t of now.targets){
    if(t.page||targets.some(o=>o.id===t.id)||t.kind==="agent"&&!scopes.includes(t.parent))continue;
    seatName(t);targets.push(t);colour();
    pages[t.id]={};talks.push(t.id);
    if(t.kind==="agent")agents.set(t.id,t);else{projects[t.id]=t.title;tools[t.id]={};scopes.push(t.id);}
    document.dispatchEvent(new CustomEvent("joined",{detail:t}));
    if(t.kind==="controller")load(t.id);else if(t.parent===space)rail();
  }
  return now.targets.length===targets.length&&now.targets.every(t=>targets.some(o=>bare(o)===bare(t)))&&JSON.stringify(now.providers)===JSON.stringify(providers);
}
// Tells once how the setting up of a new project ended, also when the owner was away or loaded the page again in between.
const WAITING=HUB+"-opening",LONG=120000;
let localOpening,failedNotice;
async function opened(rows=[],checked=false){
  let had=localOpening;
  if(!had)try{had=JSON.parse(localStorage.getItem(WAITING));}catch{/* Storage is off. */}
  had||={};
  const next=Object.fromEntries(rows.map(p=>[p.id,p.state]));
  if(failedNotice&&next[failedNotice.id]!=="failed"){
    if(failedNotice.hide===toast.hide)toast.hide?.();
    failedNotice=null;
  }
  // A single toast has room for one result. Keep the rest for the next visible poll.
  let free=!document.hidden&&!document.querySelector("dialog[open]")&&document.querySelector("#toast")?.hidden!==false;
  for(const p of rows)if(p.state==="failed"&&had[p.id]!=="failed"){
    if(!free){delete next[p.id];continue;}
    free=false;
    toast(tr`The new project “${p.title}” could not be set up: ${say(p.note)||tr`no reason was given`}`,()=>document.querySelector("[data-new-project]").onclick(),tr`Look`,LONG);
    failedNotice={id:p.id,hide:toast.hide};
  }
  for(const id of Object.keys(had).filter(id=>!rows.some(p=>p.id===id))){
    if(!free){next[id]=had[id];continue;}
    if(!projects[id]&&!checked){
      await grow();
      // Another tab may have told the owner while the new names were on the way.
      if(rows===dashboard?.opening)return opened(rows,true);
      return;
    }
    if(projects[id]){
      free=false;
      toast(tr`The new project “${projects[id]}” is ready.`,()=>go(chatPath(id)),tr`Open`,LONG);
    }
  }
  if(JSON.stringify(next)===JSON.stringify(had))return;
  try{localStorage.setItem(WAITING,JSON.stringify(next));localOpening=null;}
  catch{localOpening=next;}
}
// The settings lie over a page and have no page of their own.
async function settingsHere(part){
  const target=part?chatPath("host"):current||chatPath(space);
  history.replaceState({space,previous},"","#"+target);
  if(part||!current)await route();
  const here=epoch;
  await initial;
  if(here!==epoch||current!==target)return;
  settings();
  const box=part&&document.getElementById(part);  // A link in a chat leads straight to its part, unfolded.
  if(box){box.open=true;box.scrollIntoView();}
}
async function route(stay){
  const returning=stay?.type==="hashchange";
  stay=stay===true;
  await gathered;  // A field that is drawn earlier would miss the draft of a closed window, and write over it.
  if(/^#settings(\/cloud)?$/.test(location.hash))return settingsHere(location.hash.slice(10));
  const n=++epoch,asked=/^#(?:chat|task|brief|pictures|tool)\/([a-z0-9-]+)/.exec(location.hash)?.[1];
  // A workspace that was opened after this page.
  if(asked&&!targets.some(t=>t.id===asked)){
    const read=await grow().then(()=>true,()=>false);
    if(n!==epoch)return;
    if(read&&!targets.some(t=>t.id===asked))toast(tr`There is no such workspace, or it was closed.`);
  }
  const next=normalize();
  if(editor){
    if(!await editor.flush()){
      if(n===epoch){
        history.replaceState(null,"","#"+current);
        toast(tr`This is not saved yet, so the page stays open. ${$("#save-state")?.textContent||""}`);
      }
      return;
    }
    if(n!==epoch)return;
    editor=null;
  }
  remember();
  if(["task","chat","consult"].includes(current.split("/")[0]))previous=current;
  const [key,a,b,c]=next.split("/");
  const agent=key==="chat"&&agents.get(a);
  // Shared pages keep the workspace and return link of this history entry.
  const shared=key==="briefing"||key==="tasks";
  const saved=shared&&history.state;
  const restored=saved&&scopes.includes(saved.space);
  if(restored)previous=saved.previous;
  else if(shared)history.replaceState({space,previous},"");
  const s=shared?(restored?saved.space:space):agent?agent.parent:["task","tool","chat","consult","pictures","brief"].includes(key)?a:"host";
  if(!scopes.includes(s)){
    history.replaceState(null,"","#chat/host");
    return route();
  }
  if(asked&&key==="chat"&&asked!==a)history.replaceState(null,"","#"+next);
  if(space!==s)$("#find").value="";
  current=next;space=s;card=null;
  try{sessionStorage.setItem(LAST,s);}catch{/* Private window. */}
  // Tasks, reports and the tools of the server keep the picture of the workspace.
  background(s,agent||key==="chat"?next:key==="pictures"?"pictures/"+a:key==="tool"&&s!=="host"?["tool",a,b].join("/"):"");
  $("#notice").textContent="";
  if($("#viewer").open)$("#viewer").close();
  dispose(view);view.replaceChildren();
  setTimeout(()=>{if(n===epoch&&!view.childElementCount)view.innerHTML=`<div class="workspace">${empty(tr`Loading…`)}</div>`;},700);
  floating.page(next,s);
  const found=returning&&lastSearch&&history.state?.find===lastSearch.key;
  if(found)$("#find").value=lastSearch.query;
  else if(returning&&lastSearch&&!$(".find").hidden){search(false);sidebar(false);}
  rail();
  if(found){sidebar(true);search(true);$("#list").scrollTop=lastSearch.top;}
  const rerender=()=>{if(current===next)return route(true);};
  const title=tools[s][b]||tools.host[key]||projects[s];
  const data=store[s];
  const brief=data?.management?.[0];
  const summary=[brief?.summary,brief?.next,data&&(tr`${data.total} ${many(data.total,"task","tasks")}`+" · "+tr`last read ${when(data.at)}`)].filter(Boolean).join("\n")||tr`No project brief yet`;
  topic(title,projects[s],summary);
  const noted=id=>{
    const box=$("#topic .topic-name");
    box.onpointerenter=()=>{box.title=sessionNote(id);};
  };
  try{
    if(agent){
      topic(agent.title,agent.ai?tr`Connected by ${projects[agent.parent]} itself`+" · "+agentFor(a):tr`Permanent agent`+" · "+agentFor(a),agent.about,agentFor(a));whenShown($("#topic h1"),agent.title,agent.id,text=>{$("#topic h1").textContent=text;});noted(a);
      const root=chat(a);
      decorateComposer(root,a);
      view.append(root);
    }else if(key==="chat"){
      topic(tr`${projects[s]} controller`,standingIn(s)?tr`Codex standing in`:tr`Permanent controller`+" · "+agentFor(s),summary,agentFor(s));noted(s);
      const root=chat(s);
      decorateComposer(root,s);
      view.append(root);
      const receipts=(data?.pending||[]).length;
      if(receipts)$("#notice").textContent=tr`${receipts} ${many(receipts,"request","requests")} waiting to be logged by the project`;
    }else if(key==="briefing"){
      topic(tabName(a),a==="decide"?tr`Questions and choices`:tr`All workspaces`,summary,"");
      $("#topic .topic-name").insertAdjacentHTML("afterbegin",jump(previous,tr`← Back`,"back"));
      const root=await reportsPage({tab:a,only:b,entry:c,projects,states,toast,issues:dashboard?.issues||[],
        unread:(total,by)=>n===epoch&&recount("reports",total,by),
        decide:{post,say:(s,words,pairs)=>quote(s,words)&&(tellOwn(s,pairs),go(chatPath(s)),true),native:permits,openNative:()=>$("#decisions").showModal(),waiting:(total,by)=>n===epoch&&recount("asks",total,by),
          agent:seat=>agents.has(seat)?" · "+titleOf(agents.get(seat)):""}});
      if(n!==epoch)return;
      view.replaceChildren(root);
    }else if(key==="task"&&/^[a-zA-Z0-9_-]{1,30}$/.test(b||"")){
      const [task,messages]=await Promise.all([api(link(s,b)),api("ultra/"+s+"/"+b+"/messages")]);
      if(n!==epoch)return;
      taskDetail(task,messages,c);
    }else if(key==="pictures"){
      topic(tr`Picture review`,projects[s],summary,"");
      $("#topic .topic-name").insertAdjacentHTML("afterbegin",jump(previous,tr`← Back`,"back"));
      const root=await picturesPage({space:s,id:b,go,toast,quote:(text,now)=>quote(s,text,now),
        seen:id=>{if(store[s]?.pictures?.id===id)store[s].pictures.fresh=false;rail();},
        home:{away:()=>store[s]?.pictures?.away,put:(away,id)=>putAway(s,away,id)}});
      if(n!==epoch)return;
      view.replaceChildren(root);
    }else if(key==="brief"){
      topic(tr`Brief`,projects[s],summary,"");
      $("#topic .topic-name").insertAdjacentHTML("afterbegin",jump(previous,tr`← Back`,"back"));
      // The page is the brief. The small panel would say it twice.
      $("#topic .mini-wrap").remove();$("#miniPanel").hidden=true;$("#thread").classList.remove("hasPin");
      const root=await briefPage({space:s,projects,toast});
      if(n!==epoch)return;
      view.replaceChildren(root);
    }else if(key==="tasks"&&a==="sessions"){
      topic(tr`Sessions`,tr`Time worked and compactions`,summary,"");
      $("#topic .topic-name").insertAdjacentHTML("afterbegin",jump(previous,tr`← Back`,"back"));
      const root=await healthPage({projects,agents});
      if(n!==epoch)return;
      view.replaceChildren(root);
    }else if(key==="tasks"){
      topic(tr`Tasks`,tr`What each workspace is doing now`,summary,"");
      $("#topic .topic-name").insertAdjacentHTML("afterbegin",jump(previous,tr`← Back`,"back"));
      view.replaceChildren(tasksPage(a,icon));
    }else if(key==="consult")consult(temps.get(b));
    else{
      const bodyKey=key==="tool"?b:key;
      if(!Object.hasOwn(tools[s],bodyKey))throw new Error(tr`Unknown page of this workspace.`);
      topic(title,projects[s],summary,"");
      $("#topic .topic-name").insertAdjacentHTML("afterbegin",jump(previous,tr`← Back`,"back"));
      const host=s==="host"?await import("./ultra-host.js"):null;
      if(n!==epoch)return;
      const result=host?await host.hostView(bodyKey,stay&&bodyKey==="rules"&&a==="context"?"":a,rerender,toast,propose):
        // Only a workspace with pages of its own, see hub/extras.py, brings this file.
        await (await import("./ultra-studio.js")).studioView({s,key:bodyKey,focus:c,quick:named(pages[s].quick),store:store[s],jump,management,overview,post,thumbnails,dispose,go,toast});
      if(n!==epoch)return;
      view.replaceChildren(result.root);
      result.wire?.();
      if(bodyKey==="server"){
        // Temperatures first. The sign-in states change rarely.
        (result.root.querySelector(".load")?.nextElementSibling||result.root.firstElementChild).insertAdjacentHTML("afterend",`<div class="u-grid">
          <section class="u-card"><h3>${tr`Model connections`}</h3><div id="modelStates"></div><button id="verifyModels" class="soft">${tr`Check sign-in`}</button></section>
          <section class="u-card"><h3>${tr`Controller connections`}</h3><div id="projectStates"></div></section></div>`);
        status();
        $("#verifyModels").onclick=guarded(checkProviders);
      }
      editor=result.editor;
    }
    if(n===epoch)diskNotice();
    if(n===epoch&&!agent&&!["task","consult","brief"].includes(key))panelBrief(s);
    if(n===epoch&&positions.has(next)&&!(key==="briefing"&&c)&&(stay||!(key==="rules"&&a==="context")))requestAnimationFrame(()=>{
      const box=view.querySelector(".workspace,.dialogue,#flow");
      if(n!==epoch||!box)return;
      const at=positions.get(next);  // A number where the page could not be drawn the last time.
      if(box.matches(".reports-page")&&at.opened)backTo(box,at);else box.scrollTop=at.top??at;
    });
  }catch(err){
    if(n!==epoch)return;
    // Also a part of the page itself may not have come.
    const away=err.away||err instanceof TypeError&&/import|module/i.test(err.message);
    view.innerHTML=`<div class="workspace">`+empty(away?tr`The server is not answering.`+(english?" ":"")+tr`Trying again by itself.`:err.message||tr`Cannot be read right now`)+`<div class="row wrap ways">${jump(chatPath(s),tr`Back to the controller`)+jump("tasks",tr`Tasks`)+jump("briefing",tr`Reports`)}</div></div>`;
    if(away)again(n);
  }
}
// The page comes by itself once the server answers. Until then it stays quiet and does not flicker.
function again(n){
  setTimeout(async()=>{
    if(n!==epoch)return;
    if(document.hidden)return document.addEventListener("visibilitychange",()=>again(n),{once:true});
    try{await readDashboard();}catch{return again(n);}
    if(n!==epoch)return;
    if(document.hidden)return again(n);
    await refreshBoards();
    if(n===epoch)document.hidden?again(n):route();
  },4000);
}
// The Agents of a workspace count with it.
function about(s){
  const room=dashboard?.spaces?.[s]||{},ids=[s,...agentsOf(s).map(a=>a.id)],permits=decisionCounts();
  return {...controllerStatus(s),doing:noteOf(s),answered:room.answered,reports:room.reports||0,
    asks:ids.reduce((n,id)=>n+(permits[id]||0),room.asks||0),fresh:ids.some(floating.fresh)};
}
const switcher=startSwitcher({nav:$("nav"),spaces:scopes,titles:projects,short:shortNames,face:floating.head,about,
  queue:()=>dashboard?.opening||[],go:s=>go(chatPath(s))});
// Another controller took over in a chat. Its face and name change in place, the conversation stays as it is.
document.addEventListener("holder",({detail:s})=>{
  const who=agentFor(s),faces=[chat(s).querySelector(".receiver .portrait")];
  if(current===chatPath(s)){
    faces.push($("#topic .portrait"));
    $("#topic .meta span").textContent=standingIn(s)?tr`Codex standing in`:tr`Permanent controller`+" · "+who;
    document.body.dataset.model=avatar(who)||"";
  }
  for(const el of faces)if(el)el.outerHTML=chatFace(s);
  if(s===space)rail();
});
document.addEventListener("duty",e=>shiftDialog(e.detail,{modal,sheet,panel,toast,guarded}).catch(report));
for(const b of document.querySelectorAll("[data-new-project]"))b.onclick=()=>{sidebar(false);newProject({modal,sheet,panel,toast,guarded,filed:pulse}).catch(report);};
document.addEventListener("click",e=>{
  const image=e.target.closest("[data-thumb]");
  if(image&&image.closest(".u-row")){
    const [s,id,pin]=image.dataset.thumb.split("/");
    go("task/"+s+"/"+id+"/"+pin);return;
  }
  const el=e.target.closest("[data-go]");
  if(el)go(el.dataset.go,$("#list").contains(el));
});
pushable($("#hosted"),{row:".putaway",busy:on=>{pushing=on;},done:(s,id)=>putAway(s,true,id)});
$("#menu").onclick=()=>narrow.matches?sidebar(true):keep(!main.classList.contains("noList"));
let saved;
try{saved=localStorage.getItem(HUB+"-rail");}catch{/* Use the default. */}
// An upright screen gives its width to the conversation unless the owner opened the list.
// So does a phone that lies on its side: it is wide enough for the list and too low for both.
const usualFold=()=>fold(saved?saved==="shut":!narrow.matches&&matchMedia("(orientation:portrait),(pointer:coarse) and (max-height:500px)").matches);
usualFold();
$("#searchOpen").onclick=()=>search($(".find").hidden);
narrow.onchange=()=>{main.classList.remove("showList");$("header").inert=$("#thread").inert=false;$("#menu").setAttribute("aria-expanded",false);usualFold();};
$("#closeRail").onclick=$("#cover").onclick=()=>sidebar(false);
$("#home").onclick=()=>go(chatPath(space));
$("#briefs").onclick=()=>go("briefing");
$("#pendingButton").onclick=()=>go("briefing/decide");
$("#manager").onclick=settings;
sunSwitch($("#sun"));
// A file dropped beside the chat must not replace the page.
for(const kind of ["dragover","drop"])addEventListener(kind,e=>{if(e.dataTransfer?.types.includes("Files"))e.preventDefault();});
$("#find").oninput=()=>{alsoCalled("","","");rail();};
document.addEventListener("translated",()=>{if($("#find").value.trim())rail();});
// Enter opens the first thing that was found, the arrows go through all of them.
$("#find").onkeydown=e=>{
  if(e.key!=="Enter"&&e.key!=="ArrowDown"||e.isComposing)return;
  const first=$("#list [data-go]");
  if(!first||e.key==="Enter"&&!$("#find").value.trim())return;
  e.preventDefault();
  if(e.key==="ArrowDown")first.focus();
  else go(first.dataset.go,true);
};
$("#list").addEventListener("keydown",e=>{
  const step={ArrowDown:1,ArrowUp:-1}[e.key];
  if(!step||!$("#find").value.trim())return;
  const all=[...$("#list").querySelectorAll("[data-go]")],at=all.indexOf(document.activeElement);
  if(at<0)return;
  e.preventDefault();
  (all[at+step]||(step<0?$("#find"):all[at])).focus();
});
$("#shut").onclick=()=>briefPanel(false);
$("#pin").onclick=()=>{pinned=!pinned;briefPanel(true);};
$("#close").onclick=()=>sheet.close();
$("#create").onclick=guarded(chooseAgent);
$("#refresh").onclick=guarded(reloadByHand);
startDesktop({settle,toast,nothingLost,reload,keep:keepDrafts,waits:()=>blocked(tr`Update`)||(editor?.pending()?tr`Something is not saved yet. Save it before you update.`:"")});
document.addEventListener("keydown",e=>{
  if((e.metaKey||e.ctrlKey)&&e.key.toLowerCase()==="k"&&!$("dialog[open]")){
    e.preventDefault();sidebar(true);search(true);
  }
  if(e.key==="Escape"&&!e.defaultPrevented&&!e.isComposing&&!$("dialog[open]")){
    const at=document.activeElement,railOpen=narrow.matches?main.classList.contains("showList"):!main.classList.contains("noList");
    if(railOpen&&!$(".find").hidden&&($("#rail").contains(at)||$("#miniPanel").hidden))search(false);
    else if(narrow.matches&&main.classList.contains("showList"))sidebar(false);
    else if(!$("#miniPanel").hidden)briefPanel(false);
  }
});
document.addEventListener("workstatus",status);
// Another width, another number, another workspace or a font that arrived late: measure again, outside of the observer's own round.
const watchBar=new ResizeObserver(changes=>{
  const recent=changes.find(change=>change.target.id==="recent");
  if(recent)switcher.hideFaces(recent.contentRect.width===0);
  requestAnimationFrame(fitBar);
});
for(const part of ["body>header","header .workspaces","#switch","#recent","#hardware","#connections","header .tools"])watchBar.observe($(part));
fitBar();
window.addEventListener("beforeunload",e=>{if(editor?.pending()){e.preventDefault();e.returnValue="";}});
window.addEventListener("hashchange",route);
window.addEventListener("pagehide",e=>{leaving();if(!e.persisted)dispose(view);if($("#viewer").open)$("#viewer").close();});
startChats();
startOverview(go);
document.addEventListener("helpers",rail);
startBackgrounds(scopes);
const initial=Promise.allSettled([refreshBoards(),readDashboard()]);
if(location.pathname.startsWith("/studio")){
  const old=former("/studio"),hash=location.hash||(old?"#chat/"+old:""),route=pages[old]?.routes?.[hash.slice(1)];
  history.replaceState(null,"","/ultra"+(route?"#"+toolPath(old,route):hash));
}else if(former("/tasks")&&location.pathname==="/tasks"&&/^#[A-Za-z0-9_-]{1,30}$/.test(location.hash)){
  history.replaceState(null,"","/ultra#task/"+former("/tasks")+"/"+location.hash.slice(1));
}
{
  // Back from the sign-in at Google. The answer is good for one use and must not stay in the address.
  const found=Object.fromEntries(new URLSearchParams(location.search));
  if(found.state&&(found.code||found.error)){
    cameBack({state:found.state,code:found.code});
    history.replaceState(null,"",location.pathname+"#settings/cloud");
  }
}
if(normalize().startsWith("chat/"))route();
else initial.then(()=>{if(!current)route();});
setInterval(()=>{if(!document.hidden){tick();status();}},5000);
// The sign-in lights check themselves. A reading counts for ten minutes. Without an AI that can answer, the page begins with the accounts.
const plain=!location.hash||location.hash==="#chat/host";
checkProviders().then(()=>{if(plain&&availability?.alone&&current==="chat/host")go("accounts");});
setInterval(()=>{if(!document.hidden)checkProviders();},480000);
// Temperatures move faster than the boards.
async function pulse(){
  if(document.hidden)return;
  try{await readDashboard();}catch{/* Keep the last reading with its age. */}
}
setInterval(pulse,20000);
document.addEventListener("visibilitychange",()=>{if(!document.hidden){tick();status();}pulse();});
// A phone freezes a page in the background, often for hours. Pages that do not read again by themselves would then show the old state.
let left=0;
document.addEventListener("visibilitychange",()=>{
  if(document.hidden){left=Date.now();return;}
  if(!left||Date.now()-left<LONG_AWAY)return;
  left=0;
  if(/^(briefing(?!\/decide)|brief|pictures|usage|storage|projects|contexts|accounts)(\/|$)/.test(current)&&!editor&&!$("dialog[open]")&&!view.querySelector("textarea:focus,input:focus"))route();
});
setInterval(async()=>{
  if(document.hidden)return;
  await refreshBoards();
  for(const t of temps.values()){
    if(!t.started||t.busy||t.archived||t.closed)continue;
    try{
      const state=await post(t.space,{op:"status",room:t.id},"consult");
      if(["closed","absent"].includes(state.state)&&!t.busy){
        t.closed=true;t.status=state.state==="closed"?tr`Ended`:tr`Original subscription to be checked`;
        if(current==="consult/"+t.space+"/"+t.id)consult(t);
        rail();
      }
    }catch{}
  }
},60000);
document.documentElement.dataset.ready="1";
try{const part=sessionStorage.getItem(REOPEN);if(part){sessionStorage.removeItem(REOPEN);initial.then(settings).then(()=>document.getElementById(part)?.scrollIntoView());}}catch{/* Nothing was kept. */}
