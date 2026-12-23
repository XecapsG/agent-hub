import {english,language,large,lower,many,say,starter,tr} from "./lang.js";
import {api,esc,age,when,source,tick,opt,empty} from "./ui.js";
import {agentFor,controllerStatus,linkFor,sessionNote} from "./rules.js";
import {providers,targets} from "./targets.js";
import {chat,noteOf,startChats} from "./chat.js";
import {crewLine,helpersBox,helping,showHelpers,startOverview,tasksPage,who} from "./overview.js";
import {decisionCounts} from "./attention.js";
import {hostView} from "./ultra-host.js";
import {dispose,thumbnails,viewer} from "./ultra-viewer.js";
import {newProject} from "./newproject.js";
import {shiftDialog} from "./shift.js";
import {picturesPage} from "./pictures.js";
import {pushable} from "./putaway.js";
import {promptSwitch} from "./prompts.js";
import {background,startBackgrounds} from "./backgrounds.js";
import {avatar,face,looksPanel,seat} from "./faces.js";
import {briefCard,briefPage} from "./brief.js";
import {healthPage} from "./health.js";
import {reportsPage,tabName} from "./reports.js";
import {sayThis,startFloating} from "./floating.js";
import {desktopRow,startDesktop} from "./desktop.js";
import {devicesRow} from "./devices.js";
import {startSwitcher} from "./switcher.js";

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
 pulse:"M2.5 12h4l2.6-6.5 4.7 13 2.6-6.5h5.1",
 brush:"M20 4c-4.3 1.5-8.3 4.7-10.7 8.6l2.1 2.1C15.3 12.3 18.5 8.3 20 4zM8.9 13.3a3.1 3.1 0 0 0-3.2 3c0 1.6-.7 2.5-2.2 2.9 2.5 1.6 7.7 1.3 7.8-3.2M18.4 15.0q0.34 2.06 2.4 2.4-2.06 0.34-2.4 2.4-0.34-2.06-2.4-2.4 2.06-0.34 2.4-2.4z",
 book:"M12 6.2C9.8 4.6 6.9 4.2 4 4.7a.9.9 0 0 0-.8.9v11.8c0 .6.5 1 1.1.9 2.7-.4 5.4 0 7.7 1.7 2.3-1.7 5-2.1 7.7-1.7.6.1 1.1-.3 1.1-.9V5.6a.9.9 0 0 0-.8-.9c-2.9-.5-5.8-.1-8 1.5zM12 6.2V20",
 page:"M13.5 3.5H7a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V9zM13.5 3.5V7a2 2 0 0 0 2 2H19M9 13h6M9 16.5h4"
};
// Closed shapes. ultra.css fills them faintly.
const duo=new Set(["image","settings","pin","layers","agent","search","archive","clock","brush","book","page"]);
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
 host:{plan:tr`Plan`,requests:tr`Resource requests`,server:tr`Hardware and services`,projects:tr`Projects and agents`,storage:tr`Storage`,usage:tr`Usage and quota`,contexts:tr`Context size`,accounts:tr`AI accounts`,rules:tr`General rules`,git:"Git"}
};
// Any other workspace starts without tools of its own. The colours come with the table.
const shortNames=Object.fromEntries(targets.filter(t=>t.short).map(t=>[t.id,t.short]));
for(const s in projects)tools[s]??=named(pages[s].tools);
// The server writes the name of this Hub into the page.
const brand=$("#home>span").textContent;
const colours=new CSSStyleSheet();
colours.replaceSync(targets.filter(t=>t.colour).map(t=>`[data-space="${t.id}"]{--space:${t.colour}}`).join(""));
document.adoptedStyleSheets=[...document.adoptedStyleSheets,colours];
const states={active:tr`In progress`,blocked:tr`Blocked`,review:tr`In review`,paused:tr`Paused`,queued:tr`Queued`,done:tr`Done`};
const scopes=Object.keys(projects), store={}, offline={}, loads={}, draft=new Map(), positions=new Map(), temps=new Map();
const view=$("#view"),sheet=$("#sheet"),panel=$("#panel"),main=$("main");
const uid=()=>Array.from(crypto.getRandomValues(new Uint8Array(16)),b=>b.toString(16).padStart(2,"0")).join("");
const jump=(path,text,cls="soft")=>`<button type="button" class="${cls}" data-go="${esc(path)}">${text}</button>`;
const chatPath=s=>"chat/"+s, taskPath=t=>"task/"+t.space+"/"+t.id, toolPath=(s,k)=>s==="host"?k:"tool/"+s+"/"+k;
const all=()=>scopes.flatMap(s=>store[s]?.rows||[]);
function label(t){
  if(t.held)return tr`Paused, to be checked`;
  if(t.state!=="active")return states[t.state]||tr`Status to be checked`;
  if(!t.startedAt)return t.acceptedAt?(tr`Accepted`+" · "+tr`not started`):(tr`Logged`+" · "+tr`start not confirmed`);
  const age=Date.now()/1000-t.at;
  return age>=-30&&age<600?tr`Running`:(tr`In progress`+" · "+tr`current state unknown`);
}
const unfolded=new Set();
// The owner mostly talks to the controller, so the task box starts shut and remembers being opened.
try{if(localStorage.getItem(HUB+"-tasks")==="open")unfolded.add("tasks");}catch{/* Private window. */}
// Tasks and reports have no workspace in their address, so a page that loads again asks for the last one.
const LAST=HUB+"-space";
let space="host",current="",previous="chat/host",epoch=0,editor=null,card=null,pinned=false,dashboard;
try{if(scopes.includes(sessionStorage.getItem(LAST))){space=sessionStorage.getItem(LAST);previous=chatPath(space);}}catch{/* Private window: begin with the host. */}
let toastId;
function toast(text,undo){
  clearTimeout(toastId);
  $("#undo").hidden=!undo;
  $("#undo").onclick=()=>{$("#toast").hidden=true;undo();};
  $("#toast span").textContent=text;
  $("#toast").hidden=false;
  toastId=setTimeout(()=>$("#toast").hidden=true,undo?9000:5500);
}
// A field takes only what fits and drops the end of a long text without a word.
document.addEventListener("paste",e=>{
  const field=e.target,most=field.maxLength;
  if(!(most>0)||e.defaultPrevented)return;
  const text=e.clipboardData.getData("text/plain").replaceAll("\r\n","\n"),room=most-field.value.length+field.selectionEnd-field.selectionStart;
  if(text.length>room)toast(tr`Too long: ${most} characters fit here, the last ${text.length-room} were left out. You can save it as a file and drag it into the chat.`);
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
function guarded(action){
  return async event=>{
    const button=event.currentTarget;
    if(button.inert)return;
    button.inert=true;
    try{await action(event);}
    catch(err){report(err);}
    finally{button.inert=false;}
  };
}
async function post(target,fields,route="task",signal){
  const response=await fetch("/controller/"+route,{method:"POST",mode:"same-origin",redirect:"error",cache:"no-store",signal,
    headers:{"Content-Type":"application/json","X-Hub":"1"},body:JSON.stringify({...fields,target})});
  if(response.ok&&response.headers.get("Content-Type")?.startsWith("image/"))return response.blob();
  if(response.ok&&fields.action==="model")return response.arrayBuffer();
  const json=await response.json();
  if(!response.ok){const error=new Error(say(json.error)||tr`Not confirmed as sent`);error.status=response.status;throw error;}
  return json;
}
const requests=new Map();
async function submit(s,fields){
  const token=JSON.stringify([s,fields]);
  let receipt=requests.get(token);
  if(!receipt){
    const check=await post(s,{renew:true},"status");
    if(check.state!=="idle")throw new Error(tr`The controller is busy, so this was not sent. You can add it in the controller’s chat.`);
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
  throw new Error(tr`Delivery needs checking, and it was not sent again. Request ${receipt}`);
}
const statusText=s=>({idle:tr`Connected`,active:tr`Busy`,offline:tr`Disconnected`})[controllerStatus(s).state]||tr`Status unknown`;
const agentText=id=>linkFor(id)?agentFor(id)+" · "+linkFor(id).text:agentFor(id)+" · Agent · "+(controllerStatus(id).state==="active"?tr`Working`:statusText(id));
// The mark before that line: at work, or cut off. Everyone else needs none.
const liveMark=id=>({busy:"working",active:"working",offline:"off"})[linkFor(id)?.link||controllerStatus(id).state]||"";
// Accounts in the top bar. The programs of Antigravity serve the Gemini models.
const accounts=Object.fromEntries(providers.toSorted((a,b)=>(b.id==="claude")-(a.id==="claude")).map(p=>[p.id,p.bar])),makers=Object.fromEntries(providers.map(p=>[p.id,p.name]));
let availability=null;
function providerState(key){
  if(key==="deepseek")return dashboard?.quota?.deepseek?.day?dashboard.payer?`Connected · used by ${dashboard.payer}`:"Connected":"Pay as you go";
  // Grok has no sign-in query, and a program cannot ask this build for its plan. Only a reading by the program proves a sign-in.
  if(key==="grok")return dashboard?.quota?.grok&&!dashboard.quota.grok.old&&!dashboard.quota.grok.manual?"Signed in":"Sign-in unknown";
  const passed=Date.now()/1000-availability?.at;
  const state=passed>=-30&&passed<600?availability.providers?.find(p=>p.id===key)?.state:"";
  if(state)return state;
  if(scopes.some(s=>agentFor(s)===makers[key]&&["idle","active"].includes(controllerStatus(s).state)))return "Controller connected";
  return "Sign-in unknown";
}
async function checkProviders(){
  try{
    const res=await fetch("/controller/accounts",{method:"POST",headers:{"X-Hub":"1","Content-Type":"application/json"},
      mode:"same-origin",cache:"no-store",redirect:"error",signal:AbortSignal.timeout(15000),body:JSON.stringify({verify:true})});
    if(!res.ok)throw Error();
    availability=await res.json();
  }catch{availability=null;}
  status();
}
// What an account has left: the short form for the bar, and the rest of the sentence in its tooltip.
const renews=q=>q.reset?" · "+tr`resets ${when(q.reset)}`:"";
// The last number stands until its window ends, dimmed once it is old. After that nobody knows what is left.
const plan=(q,state)=>{
  const over=q?.reset&&q.reset*1000<=Date.now();
  return [/Signed out/.test(state)?tr`Signed out`:q&&!over?Math.round(q.left)+"%":"—",
    !q?(" · "+tr`No reading yet`):over?(" · "+tr`past its reset time, no new reading yet`):" · "+tr`${q.left}% left, read ${age(q.at)}${renews(q)}`,q?.old&&!over];
};
const grokPlan=q=>[q&&!q.old?Math.round(q.left)+"%":"—",tr`${!q?(" · "+tr`No reading yet`):q.old?(" · "+tr`past its reset time, no new reading yet`):" · "+tr`${q.left}% left, ${q.manual?tr`entered`:tr`read`} ${age(q.at)}${renews(q)}`}. This is the quota of the Grok command line on this server. The website may show another number.`];
const money=q=>{
  const b=q?.balance,used=q?.tokens?" · "+tr`${large(q.tokens,Math.round)} tokens recorded, ${large(q.day,Math.round)} in the last 24 hours`:"";
  const all=b?[b,...b.others||[]]:[],each=f=>all.map(m=>m.sign+f(m.total));
  return [b?each(n=>b.others||Math.abs(n)>=100?Math.round(n):n.toFixed(1)).join("+"):"—",(b?" · "+tr`balance ${each(n=>n.toFixed(2)).join(" + ")}, ${age(b.at)}${b.old?tr`, no newer balance`:""}`:(" · "+tr`balance not connected yet`))+used];
};
// What the English prompts of the last day took. The usage page has the parts.
const few=n=>n<1000?String(n):large(n,v=>String(Number(v.toFixed(v>=100?0:1))));
const prompted=q=>q?`<span class="signal prompts" title="${esc(tr`English prompts, last 24 hours: Chinese to English ${q.english.calls} ${many(q.english.calls,"time","times")}, ${few(q.english.tokens)} tokens; English polished ${q.polish.calls} ${many(q.polish.calls,"time","times")}, ${few(q.polish.tokens)} tokens; about $${q.dollars.toFixed(4)}`+(q.speech?tr`. Speech becomes text on this server and uses no tokens`:""))}">${tr`Prompts`}<b>${few(q.tokens)}</b></span>`:"";
const permits=()=>Object.values(decisionCounts()).reduce((a,b)=>a+b,0);
function status(){
  const hardware=dashboard?.hardware, sample=hardware?.monitor?.latest;
  const ageSeconds=Date.now()/1000-sample?.at;
  const fresh=ageSeconds>=-30&&ageSeconds<=180;
  const memory=Number(hardware?.gpus?.[0]?.memory);
  const heat=n=>n>=90?"hot":n>=82?"warm":"";
  const metric=(name,n,suffix,tone="")=>`<span data-tone="${fresh?tone:""}">${name}<b>${fresh&&Number.isFinite(n)?Math.round(n*10)/10+suffix:"—"}</b></span>`;
  $("#hardware").hidden=!!dashboard?.lacks?.numbers;
  $("#hardware").innerHTML=metric("CPU",Math.round(sample?.cpu_temp_c),"°",heat(sample?.cpu_temp_c))+metric("GPU",Math.round(sample?.gpu_temp_c),"°",heat(sample?.gpu_temp_c))+
    metric(tr`<i>Free</i> VRAM`,memory>0&&Number.isFinite(sample?.gpu_mem_mib)?Math.round((memory-sample.gpu_mem_mib)/1024):null," G");
  $("#hardware").title=tr`Hardware read ${when(sample?.at)}. Click for hardware and services`;
  const quota=dashboard?.quota||{};
  $("#connections").innerHTML=Object.entries(accounts).map(([key,name])=>{
    const state=providerState(key),q=quota[key==="neon"?"gemini":key];
    const [left,more,past]=key==="deepseek"?money(q):key==="grok"?grokPlan(q):plan(q,state),hint=name+" · "+say(state)+more;
    return `<span class="signal" title="${esc(hint)}" data-state="${/Signed in|Connected/.test(state)?"online":/Signed out|Not found/.test(state)?"wrong":"unknown"}">${name}<b${past?' class="past"':""}${/^\d+%$/.test(left)?` data-left="${parseInt(left)<15?"little":parseInt(left)<40?"some":"much"}"`:""}>${left}</b></span>`;
  }).join("")+prompted(quota.prompts);
  for(const b of $("#connections").querySelectorAll("[data-left]"))b.style.setProperty("--left",parseInt(b.textContent));
  if($("#modelStates")){
    $("#modelStates").innerHTML=(Object.entries(accounts).map(([key,name])=>`<p>${name}&emsp;${esc(say(providerState(key)))}</p>`).join("")+"<small>"+tr`Sign-in checked: ${when(availability?.at)}`+" · "+tr`Being signed in says nothing about the quota left or the model that really runs.`+"</small>");
    $("#projectStates").innerHTML=scopes.map(s=>`<p>${projects[s]}&emsp;${statusText(s)} · ${tr`board last read ${when(store[s]?.at)}`}</p>`).join("");
  }
  const n=(dashboard?.asks||0)+permits();
  $("#pendingButton").classList.toggle("active",!!n);
  $("#decisionCount").textContent=n||"";
  const news=dashboard?.reports||0;
  $("#reportCount").hidden=!news;
  $("#reportCount").textContent=news>99?"99+":news;
  $("#briefs").title=news?tr`Reports`+" · "+tr`${news} unread`:tr`Reports`;
  $("#briefs").setAttribute("aria-label",$("#briefs").title);
  const put=(line,id,text)=>{line.textContent=text;line.dataset.live=liveMark(id);};
  if($("#hubRoom small"))put($("#hubRoom small"),space,agentFor(space)+" · "+tr`Controller`+" · "+statusText(space));
  for(const row of document.querySelectorAll("#hosted [data-agent-chat]"))put(row.querySelector("small"),row.dataset.agentChat,agentText(row.dataset.agentChat));
  switcher.paint();
}
async function load(s,action,tries=0){
  const seq=loads[s]=(loads[s]||0)+1;
  try{
    const path="ultra/"+s+"/index";
    const before=store[s];
    const result=await api(path,action?"POST":"GET",action);
    while(result.next){
      if(loads[s]!==seq)return;
      let more;
      try{more=await api(path+"/"+result.next+"/"+result.stamp);}
      catch(err){
        // The board moved while its pages were read. Read it again before calling it disconnected.
        if(tries<3 && loads[s]===seq)return load(s,undefined,tries+1);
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
  if(s===space){
    rail();
    const latest=store[s]?.rows.find(t=>t.id===card?.id);
    if(card&&latest&&latest.revision!==card.revision){
      $("#notice").textContent=tr`The project has changed. Refresh to see the new version. Your draft is kept.`;
      for(const b of view.querySelectorAll("#review,#revise,#handoff,#formal,#send,#choose"))b.disabled=true;
    }
  }
  status();
}
async function prefs(s,op,value){
  if(!store[s])throw new Error(tr`The project is not connected yet`);
  await load(s,{version:store[s].prefs.version,op,value});
}
async function restoreConsultations(s){
  const {items}=await post(s,{op:"index"},"consult");
  if(!Array.isArray(items))return;
  for(const item of items){
    const id=item.room;
    if(!/^[a-f0-9]{32}$/.test(id)||temps.has(id))continue;
    const state=item.state;
    const status={answered:tr`Answered`,released:tr`Released`,failed:tr`Not started`,busy:tr`Working`,unknown:tr`Confirmation to be checked`,detached:tr`Subscription to be checked`}[state]||tr`Status unknown`;
    temps.set(id,{id,space:s,model:item.model,title:tr`Consult ${id.slice(0,8)}`,messages:[],draft:"",started:true,
      created:item.created,updated:item.updated,archived:item.archived,closed:state!=="answered",
      uncertain:["detached","unknown","busy"].includes(state),status});
  }
  if(s===space)rail();
}
// A reading that was asked for before the owner read or answered something must not bring the old numbers back.
let counted=0;
async function readDashboard(){
  const before=counted,data=await api("ultra/host/dashboard");
  if(before!==counted&&dashboard)Object.assign(data,{reports:dashboard.reports,asks:dashboard.asks,spaces:dashboard.spaces});
  dashboard=data;status();follow(data.build);
}
// The owner has just read or answered something: the new total, and the number of each workspace.
function recount(what,total,by){
  counted++;
  if(dashboard){
    dashboard[what]=total;
    for(const [s,room] of Object.entries(dashboard.spaces||{}))room[what]=by[s]||0;
  }
  status();
}
async function refresh(){
  await Promise.allSettled([...scopes.map(s=>restoreConsultations(s)),...scopes.map(s=>load(s)),readDashboard()]);
}
const narrow=matchMedia("(max-width:730px)"),upright=matchMedia("(orientation:portrait)");
// The top bar shows as much as its free room allows, the richest form first. ultra.css says what each word means.
const forms={wide:["words all brand line","words all brand","words brand","words",""],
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
    // The tokens of the English prompts have their place on the usage page. Here they stand only where nothing gets smaller for them.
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
  menu.setAttribute("aria-label",narrow.matches?tr`Open chats`:menu.title);
  if(!narrow.matches)menu.setAttribute("aria-expanded",!shut);
}
function keep(shut){
  fold(shut);
  try{localStorage.setItem(HUB+"-rail",shut?"shut":"open");}catch{/* Private window: use the default next time. */}
}
function search(open){
  const label=$(".find"),box=$("#find");
  label.hidden=!open;
  $("#searchOpen").setAttribute("aria-expanded",open);
  if(open){box.focus();box.select();}
  else if(box.value){box.value="";rail();}
}
function sidebar(open){
  if(!narrow.matches){if(open)fold(false);return;}
  main.classList.toggle("showList",open);
  $("#menu").setAttribute("aria-expanded",open);
}
// The host shows each project's newest pictures until the owner puts them away. The project keeps its own entry.
const onDesk=s=>store[s]?.pictures&&!store[s].pictures.away;
async function putAway(s,away=true){
  const set=store[s].pictures;
  try{await api("pictures/"+s+"/"+set.id,"POST",{away});}
  catch(error){toast(tr`Could not put it away: ${error.message}`);rail();return false;}
  set.away=away;rail();
  // A list that was requested before this must not bring the row back.
  load(s).catch(()=>{});
  if(away)toast(tr`Removed from ${projects.host}. It is still in ${projects[s]}, and comes back when there are new pictures.`,()=>putAway(s,false));
  else toast(tr`Put back into ${projects.host}.`);
  return true;
}
let pushing=false;
function rail(){
  if(pushing)return;
  const data=store[space], pins=data?.prefs.pins||[], hidden=data?.prefs.hidden||{};
  const query=$("#find").value.trim().toLowerCase();
  const filtered=values=>!query||values.join(" ").toLowerCase().includes(query);
  const room=(route,title,description,owner,at,pin=false,hub=false,live="")=>`<button class="room" ${hub?'id="hubRoom"':""} aria-current="${route===current}" data-go="${esc(route)}">
    ${face(owner,route)}<span class="fill"><span class="row">${pin?icon("pin"):""}<b class="fade fill">${esc(title)}</b>${at?"<time>"+esc(age(at))+"</time>":""}</span><small class="fade" data-live="${live}">${esc(description)}</small></span></button>`;
  const hosted=$("#hosted"),key=e=>e&&JSON.stringify(e.dataset),held=hosted.contains(document.activeElement)&&key(document.activeElement);
  const down=[...hosted.querySelectorAll("[data-aides]")].map(e=>[e.dataset.aides,e.scrollTop]);
  hosted.innerHTML=room(chatPath(space),tr`${projects[space]} controller`,agentFor(space)+" · "+tr`Controller`+" · "+statusText(space),agentFor(space),null,false,true,liveMark(space))+crewLine(space,icon)+helpersBox(space,icon)+
    agentsOf(space).map(a=>`<button class="room picture-room" data-agent-chat="${a.id}" aria-current="${current===chatPath(a.id)}" data-go="${chatPath(a.id)}">${agentFace(a)}
      <span class="fill"><b class="fade">${esc(a.title)}</b><small class="fade" data-live="${liveMark(a.id)}">${esc(agentText(a.id))}</small></span></button>`+helpersBox(a.id,icon)).join("")+
    (space==="host"?scopes.slice(1):[space]).map(s=>{
      const latest=store[s]?.pictures;
      if(space==="host"?!onDesk(s):!latest&&!pages[s].gallery)return "";
      const route="pictures/"+s;
      const row=`<button class="room picture-room" aria-current="${current===route||current.startsWith(route+"/")}" data-go="${route}"><span class="portrait">${icon("image")}</span>
        <span class="fill"><span class="row"><b class="fade fill">${tr`${space==="host"?projects[s]+(english?" · ":" "):""}Picture review`}</b>${latest?.fresh?('<span class="fresh">'+tr`New`+"</span>"):""}${latest?.at?"<time>"+esc(age(latest.at))+"</time>":""}</span>
        <small class="fade">${esc(latest?latest.title:tr`Pictures from the controller show up here`)}</small></span></button>`;
      return space==="host"?`<div class="putaway" data-key="${s}">${row}<button type="button" class="icon" data-away aria-label="${tr`Seen, put away the picture review of ${projects[s]}`}" title="${tr`Seen, put away. Swiping also works`}">${icon("close")}</button></div>`:row;
    }).join("");
  // An update keeps the place in a long list of helpers, and the focus.
  for(const [name,top] of down){const box=hosted.querySelector(`[data-aides="${name}"]`);if(box)box.scrollTop=top;}
  if(held)[...hosted.querySelectorAll("button")].find(b=>key(b)===held)?.focus({preventScroll:true});
  // The host's cards are plan pages, not running work. They stay in the plan tool and in search.
  const rows=(query?all():space==="host"?[]:data?.rows||[]).filter(t=>filtered([t.id,t.owner,t.title,t.delivery?.version,t.delivery?.batch,t.delivery?.path,t.summary]));
  const folder=(t)=>Object.hasOwn(hidden,t.id)?"archives":t.state==="done"&&!pins.includes(t.id)?"finished":"";
  const item=t=>room(taskPath(t),t.title,(query?projects[t.space]+" · ":"")+t.id+" · "+label(t),t.owner,t.at,t.space===space&&pins.includes(t.id),false,t.state==="active"&&label(t)===tr`Running`?"working":"");
  const waiting=t=>query||pins.includes(t.id)||t.decision?"":t.held||t.state==="paused"?"paused":["review","queued"].includes(t.state)?t.state:t.state==="active"&&!t.startedAt?"registered":"";
  const open=rows.filter(t=>query||!folder(t));
  const recent=open.filter(t=>!waiting(t)).sort((a,b)=>Number(pins.includes(b.id))-Number(pins.includes(a.id)));
  const before=$("#list").scrollTop;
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
  const notes=(offline[space]?`<p class="gold">${tr`Task board disconnected`} · ${tr`last read ${when(data?.at)}`}</p>`:"")+
    (data?.pending||[]).map(r=>`<p class="pending-note">${esc([r.id,r.requestedModel].filter(Boolean).join(" · "))} · ${r.delivery==="sent"?(tr`Sent`+" · "+tr`to be logged`):tr`Delivery to be checked`}</p>`).join("");
  const consults=local.map(t=>room("consult/"+space+"/"+t.id,t.title,t.model+" · "+t.status,t.model,t.updated)).join("");
  $("#list").innerHTML=shortcuts+(query?'<div class="cap">'+tr`Search results`+" · "+(recent.length+local.length)+"</div>"+consults+recent.map(item).join(""):
    consults+(space==="host"&&!others&&!local.length?"":line("tasks",tr`Tasks`,data||offline[space]?(recent.length?tr`${recent.length} in progress`:tr`None in progress`):tr`Loading`,shown,"task-box")+
      (shown?notes+recent.map(item).join("")+(others?line("more",tr`Other tasks`,others,deep):"")+
        (deep?folders.map(([key,name,group])=>line(key,name,group.length,unfolded.has(space+key),"deep")+(unfolded.has(space+key)?group.map(item).join(""):"")).join("")+'<button class="side-action" id="organize">'+icon("settings")+tr`Tidy-up settings`+"</button>":""):"")));
  for(const b of $("#list").querySelectorAll("[data-fold]"))b.onclick=()=>{
    const key=["tasks","more"].includes(b.dataset.fold)?b.dataset.fold:space+b.dataset.fold;
    unfolded.has(key)?unfolded.delete(key):unfolded.add(key);
    if(key==="tasks")try{localStorage.setItem(HUB+"-tasks",unfolded.has(key)?"open":"shut");}catch{/* Private window. */}
    rail();
  };
  $("#list").scrollTop=before;
  const shelves=$("#shelves");
  shelves.hidden=!deep;
  const shelf=(id,listId,title)=>{
    const group=rows.filter(t=>!query&&folder(t)===id);
    const old=$("#"+id)?.getAttribute("aria-expanded")==="true";
    const archived=id==="archives"?[...temps.values()].filter(t=>t.space===space&&t.archived):[];
    return `<button class="side-action folder" id="${id}" aria-expanded="${old}" aria-controls="${listId}">${icon(id==="finished"?"check":"archive")}${title}<span class="push">${group.length+archived.length}</span>${icon(old?"down":"right")}</button>
     <div id="${listId}" ${old?"":"hidden"}>${old?archived.map(t=>room("consult/"+space+"/"+t.id,t.title,t.model+" · "+t.status,t.model,t.updated)).join("")+group.map(item).join(""):""}</div>`;
  };
  const scroll=[$("#doneList")?.scrollTop||0,$("#archiveList")?.scrollTop||0];
  shelves.innerHTML=shelf("finished","doneList",tr`Recently finished`)+shelf("archives","archiveList",tr`Archived`);
  $("#doneList").scrollTop=scroll[0];$("#archiveList").scrollTop=scroll[1];
  for(const b of shelves.querySelectorAll(".folder"))b.onclick=()=>{b.setAttribute("aria-expanded",b.getAttribute("aria-expanded")!=="true");rail();};
  if($("#organize"))$("#organize").onclick=settings;
  const latest=space==="host"?scopes.slice(1).find(onDesk):(store[space]?.pictures||pages[space].gallery)&&space;
  const tab=(act,name,body,on)=>`<button type="button" ${act} aria-label="${name}" title="${name}"${on?' aria-current="true"':""}>${body}</button>`;
  $("#strip").innerHTML=tab(`data-go="${chatPath(space)}"`,tr`${projects[space]} controller`,chatFace(space),current===chatPath(space))+
    agentsOf(space).map(a=>tab(`data-go="${chatPath(a.id)}"`,esc(a.title),agentFace(a),current===chatPath(a.id))).join("")+
    (helping(space)?tab('data-strip="helpers"',tr`Agents helping now`+" · "+helping(space),icon("agent")+`<small>${helping(space)}</small>`):"")+
    (latest?tab(`data-go="pictures/${latest}"`,tr`Picture review`,icon("image")+(store[latest]?.pictures?.fresh?'<i class="dot"></i>':""),current.startsWith("pictures/")):"")+
    (space==="host"?"":tab('data-strip="tasks"',tr`Tasks`+" · "+tr`${recent.length} in progress`,icon("list")+`<small>${recent.length||""}</small>`))+
    tab('data-strip="search"',tr`Search`+" · Ctrl K",icon("search"))+tab('data-strip="settings"',tr`Settings`,icon("settings"));
  for(const b of $("#strip").querySelectorAll("[data-strip]"))b.onclick=()=>{
    if(b.dataset.strip==="settings"){settings();return;}
    keep(false);
    if(b.dataset.strip==="search")search(true);
    else if(b.dataset.strip==="helpers"){showHelpers(space);rail();$("#hosted [data-helpers]")?.focus();}
    else{unfolded.add("tasks");rail();}
  };
  document.body.dataset.space=space;
  switcher.show(space);
}
function settings(){
  const s=space,p=store[s]?.prefs,chatId=current.startsWith("chat/")?current.slice(5):s;
  modal(projects[s]+" · "+tr`Settings`,`<div id="settings">${Object.entries(tools[s]).map(([key,name])=>`<div class="row">${jump(toolPath(s,key),name,"fill option")}<button class="icon" title="${tr`Pin tool`}" aria-pressed="${!!p?.tools.includes(key)}" data-tool="${key}">${icon("pin")}</button></div>`).join("")}${s==="host"?"":jump("accounts",tr`AI accounts`,"option")}
  <h2>${tr`Tidy up finished chats`}</h2>
  <small>${tr`Only moves entries in the list. Pinned, undecided, paused and unsigned ones stay. Tidying up closes idle quick consults of this project. Restoring the list does not restart assistants.`}</small>
  <select id="frequency">${[24,12,0].map(n=>opt(n,n?tr`Archive ${n} hours after finishing`:tr`By hand`,p?.frequency===n)).join("")}</select>
  <small>${tr`Last tidied`} · ${when(p?.last)}</small><div class="row"><button class="soft" id="tidyNow">${tr`Tidy up now`}</button>
  <button id="restore" ${Object.keys(p?.undo||{}).length?"":"disabled"}>${tr`Undo last tidy-up`}</button></div></div>`);
  $("#settings").prepend(languagePanel(),...own?[own()]:[],looksPanel(s,projects[s],{id:chatId,title:agents.get(chatId)?.title||tr`${projects[chatId]} controller`,who:avatar(agentFor(chatId))}),floating.settings(),...devicesRow(),...desktopRow());
  panel.querySelectorAll("[data-tool]").forEach(b=>b.onclick=guarded(async()=>{await prefs(s,"tool",b.dataset.tool);settings();}));
  $("#frequency").onchange=guarded(async e=>{await prefs(s,"frequency",Number(e.target.value));settings();});
  $("#restore").onclick=guarded(async()=>{await prefs(s,"undo",null);settings();});
  $("#tidyNow").onclick=guarded(async()=>{
    await prefs(s,"organize",[]);
    const idle=[...temps.values()].filter(t=>t.space===s&&!t.archived&&!t.busy&&!t.uncertain);
    for(const t of idle)await release(t);
    settings();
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
  document.title=title+" · "+brand;
  $("#topic").innerHTML=`${current.startsWith("chat/")?chatFace(current.slice(5)):face(who,card||current.startsWith("consult/")?current:"")}<div class="topic-name fill"><h1 class="fade">${esc(title)}</h1><div class="meta"><span class="fade">${esc(meta)}</span></div></div>
    <div class="mini-wrap"><button id="details" aria-expanded="${pinned}"><span>${tr`Brief`}</span><span class="mini-version fade">${esc(say(card?.delivery?.version)||projects[space])}</span>${icon("down")}<span class="mini-next fade">${esc(say(card?.next)||opening(brief))}</span></button></div>`;
  dispose($("#brief"));
  const rows=brief.split("\n").map(r=>r.split("\t"));
  $("#brief").innerHTML=`<section>${rows.every(r=>r[1])?`<dl>${rows.map(([name,...rest])=>`<dt>${esc(say(name))}</dt><dd>${esc(say(rest.join(" ")))}</dd>`).join("")}</dl>`:`<p>${esc(brief)}</p>`}</section>`+jump(chatPath(space),tr`Back to the controller`)+jump("briefing",tr`Reports`);
  $("#details").onclick=()=>briefPanel($("#miniPanel").hidden);
  briefPanel(pinned);
}
// Everywhere but on a task, the panel holds the brief of the workspace.
const briefs={};
async function panelBrief(s){
  const here=current;
  try{
    if(!briefs[s]||Date.now()-briefs[s].at>60000)briefs[s]={...await briefCard(s),at:Date.now()};
    if(current!==here||card)return;
    const {data,html}=briefs[s];
    dispose($("#brief"));$("#brief").innerHTML=html;
    $("#details .mini-next").textContent=starter(data.lines.next||data.lines.now)||say(data.fresh);
  }catch{/* The note from the task board stays. */}
}
function briefPanel(visible){
  if(!visible)pinned=false;
  $("#miniPanel").hidden=!visible;
  $("#miniPanel").classList.toggle("pinned",pinned);
  $("#pin").hidden=false;
  $("#pin").setAttribute("aria-pressed",pinned);
  $("#thread").classList.toggle("hasPin",pinned);
  $("#details")?.setAttribute("aria-expanded",visible);
}
function thumb(t){
  const d=t.delivery;
  return d&&!t.conflict?`<span class="thumb" data-thumb="${esc(t.space+"/"+t.id+"/"+d.pin)}">${tr`Thumbnail`}</span>`:"";
}
function overview(s,kind,query=""){
  const rows=all().filter(t=>(!s||t.space===s)&&(kind!=="review"||t.delivery)&&
    [t.id,t.title,t.owner,who(t.owner),t.delivery?.version,t.delivery?.batch,t.state,label(t),t.summary].join(" ").toLowerCase().includes(query.toLowerCase()));
  const group=new Set();
  return rows.map(t=>{
    if(kind==="review"&&group.has(t.delivery.pin))return "";
    if(kind==="review")group.add(t.delivery.pin);
    return `<button class="u-row" data-go="${esc(taskPath(t)+(kind==="review"?"/"+t.delivery.pin:""))}">
    <div class="left"><small>${projects[t.space]} · ${esc(t.id)} · ${esc(t.owner?who(t.owner):tr`Not assigned`)} · ${label(t)}</small>
    <h3>${esc(t.title)}</h3><p>${esc(t.summary||tr`No public progress yet`)}</p>
    <small>${esc([t.decision&&tr`To decide: ${t.decision}`,t.next&&tr`Next: ${t.next}`,t.delivery?.batch,t.delivery?.version].filter(Boolean).join(" · "))}</small>
    <div>${source(t.at)}</div></div>${thumb(t)}</button>`;
  }).join("")||empty(tr`No matching records`);
}
function management(s){
  const data=store[s];
  return `<section class="u-card"><h3>${projects[s]} · ${offline[s]?tr`Connection lost`:tr`Management log`}</h3>
    <small>${tr`last read ${source(data?.at)}`}</small>${(data?.management||[]).map(t=>`<p>${esc([t.id,t.title,t.summary,t.next].filter(Boolean).join(" · "))}</p>${source(t.at)}`).join("")}</section>`;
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
        <p>${esc(r.text)}</p>${r.pin&&t.history.some(i=>i.pin===r.pin)?jump(taskPath(t)+"/"+r.pin,tr`See the delivery it refers to`):""}</div></article>`).join("");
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
  if(current===chatPath(s)&&!quote(s,line))toast(tr`The draft is too long or being sent. Please deal with the one in the chat first.`);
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
  const root=menu(tr`This task`+" · "+t.id,`<button class="option" id="pinTask">${p?.pins.includes(t.id)?tr`Unpin`:tr`Pin chat`}</button>
    ${t.state==="done"?`<button class="option" id="move">${hidden?tr`Back to recently finished`:tr`Move to archive`}</button>`:""}
    ${t.space==="host"?jump("plan/"+t.id,tr`Open the original plan`,"option"):""}
    <small>${tr`Tidying up only moves the chat. To archive it formally, the project has to check the current version and the independent sign-off.`}</small>`);
  root.querySelector("#pinTask").onclick=guarded(async()=>{await prefs(t.space,"pin",t.id);sheet.close();});
  const move=root.querySelector("#move");
  if(move)move.onclick=guarded(async()=>{await prefs(t.space,hidden?"restore":"organize",hidden?t.id:[t.id]);sheet.close();});
  return root;
}
function coordinate(t,action){
  const roles=store[t.space]?.members||{};
  const review=action==="review", hand=action==="handoff";
  const options=(roles[review?"reviewer":"executor"]||[]).filter(m=>review?!t.ineligible?.includes(m):![t.owner,t.reviewer].includes(m));
  const title={review:tr`Name an independent reviewer`,handoff:tr`Hand over to someone else`,archive:tr`Ask for formal archiving`}[action];
  modal(title,`<form class="stack" id="coordinate"><p>${esc(t.brief)}</p><small>${esc(t.delivery?.batch)} · ${esc(t.delivery?.pin)}</small>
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
  const formDraft=draft.get(msgKey)||{text:"",recipient:"",action:"message"};
  draft.set(msgKey,formDraft);
  const receipts=(store[t.space]?.receipts||[]).filter(r=>r.id===t.id);
  const buttons=`<div class="row wrap">
     ${canReview?('<button class="soft" id="review">'+tr`@reviewer check this version`+'</button><button id="revise">'+tr`Send back`+"</button>"):""}
     ${canReview&&t.review?.verdict==="pass"&&!t.decision?('<button class="soft" id="formal">'+tr`Ask to archive`+"</button>"):""}
     ${locked?"":('<button class="soft" id="handoff">'+tr`Hand over to someone else`+"</button>")}${Object.entries(named(pages[t.space].task)).map(([key,name])=>jump(toolPath(t.space,key),name)).join("")}${sayThis(t.space,tr`Task “${t.id} · ${t.title}”: `)}</div>`;
  const history=t.history.slice().reverse().map(d=>`<button class="work" data-open="${d.pin}">${thumb({...t,delivery:d,conflict:d.conflict})}
     <span class="caption">${esc(d.batch)} · ${esc(d.version)} ${d.conflict?tr`conflicting evidence`:d.retired?tr`older version`:""}</span></button>`).join("");
  view.innerHTML=`<div class="stream"><div id="flow">
   <h3>${tr`Logged by the project`} · ${esc(t.id)}</h3>
   ${t.requestedModel?`<small>${tr`New worker requested`} · ${tr`${esc(t.requestedModel)}. The project’s confirmation shows the model that really runs.`}</small>`:""}<p>${esc(t.summary||tr`No public progress yet`)}</p>
   <small>${t.acceptedAt?tr`Accepted ${when(t.acceptedAt)}`:tr`No sign it was accepted`} · ${t.startedAt?tr`Started ${when(t.startedAt)}`:tr`No sign it was started`}</small>
   ${t.depends?.length?`<p>${tr`Depends on ${esc(t.depends.join(tr`, `))}`}</p>`:""}
   <p>${tr`Next step: ${esc(t.next||tr`waiting for the project`)}`}</p>
   ${t.decision?`<div class="gold">${tr`Needs your decision`} · ${esc(t.decision)} ${locked?"":('<button class="soft" id="choose">'+tr`Record choice`+"</button>")}</div>`:""}
   ${t.review?`<p>${tr`Independent review`} · ${esc(who(t.review.reviewer))} · ${esc(t.review.verdict)}</p>`:""}${buttons}
   <div class="u-grid">${history}</div>
   <section id="public"></section><section id="events"></section>
   ${receipts.length?("<h3>"+tr`Deliveries`+"</h3>"):""}${receipts.map(r=>`<small>${esc(r.action)} · ${r.delivery==="sent"?tr`Sent`:tr`To be checked`} · ${esc(r.request)}</small>`).join("<br>")}
   </div></div>${locked?"":`<div id="dock"><div id="context" class="row"></div>
    <form id="compose"><button type="button" id="plus" title="${tr`Name a worker`}">${icon("plus")}</button>
    <select id="target" aria-label="${tr`Name`}">${opt("",tr`Original task`)+roles.map(m=>opt(m,who(m))).join("")}</select>
    <textarea id="draft" rows="1" maxlength="2000" required aria-label="${tr`Task message`}" placeholder="${tr`Ask the controller to log a public message…`}"></textarea>
    <button class="primary" id="send" aria-label="${tr`Send`}">${icon("up")}</button></form><div id="receipt"></div></div>`}`;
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
  const mode=action=>{
    formDraft.action=action;
    recipient.disabled=action!=="message";
    ctx.textContent={decision:tr`Only records your choice. It replaces no approval or signature`,revise:tr`Send back`+" · "+t.delivery?.version,message:tr`To this project’s controller`+" · "+tr`to be logged in the task`}[action];
    if(action!=="message"){const cancel=document.createElement("button");cancel.textContent=tr`Cancel`;cancel.onclick=()=>mode("message");ctx.append(cancel);}
  };
  text.value=formDraft.text;recipient.value=formDraft.recipient;mode(formDraft.action);
  text.oninput=()=>{
    formDraft.text=text.value;
    if(formDraft.action!=="message")return;
    const name=text.value.match(/^@([a-zA-Z0-9:_-]+)(?:\s|$)/)?.[1];
    if(name&&roles.includes(name)){recipient.value=name;formDraft.recipient=name;}
  };
  recipient.onchange=()=>formDraft.recipient=recipient.value;
  $("#plus").onclick=()=>{recipient.focus();if(!recipient.disabled)recipient.showPicker?.();};
  if($("#choose"))$("#choose").onclick=()=>{mode("decision");text.focus();};
  if($("#revise"))$("#revise").onclick=()=>{mode("revise");text.focus();};
  $("#compose").onsubmit=guarded(async e=>{
    e.preventDefault();
    const action=formDraft.action;
    const r=await submit(t.space,{action,id:t.id,revision:t.revision,message:text.value,recipient:action==="message"?recipient.value:""});
    draft.delete(msgKey);
    text.value="";
    if(text.isConnected){mode("message");$("#receipt").textContent=receiptText(r);}
    await load(t.space);
  });
}

async function chooseAgent(){
  const s=space;
  modal(tr`New agent`,`<small>${tr`Checking current subscriptions and models…`}</small>`);
  const [catalog]=await Promise.all([post(s,{op:"models"},"consult",AbortSignal.timeout(12000)).catch(()=>null),checkProviders()]);
  if(!sheet.open||s!==space)return;
  const models=catalog?.models||[];
  modal(tr`New agent`,"<h3>"+tr`Quick consult`+"</h3>"+models.map(m=>`<button class="option" data-model="${esc(m)}">${face(m)}<b>${esc(m)}</b></button>`).join("")+(models.length?`<p>${tr`An assistant is only used once you send the first line, and released after ${Math.round(catalog.timeout/60)} idle minutes or when you archive it. A refresh keeps only the id, model, time and status. The text stays on this page.`}</p>`:
     empty(tr`No subscription model is confirmed for quick consults, so no assistant was started.`))+"<h3>"+tr`Ask the ${projects[s]} controller for a new worker`+"</h3>\n    <small>"+tr`This takes you to the controller’s chat with the first words already in the box. Add the task and send it. The controller sees it only then.`+"</small>"+["claude","neon","codex"].map(id=>[id,makers[id]]).map(([key,name])=>`<button class="option" data-worker="${name}">${face(name)}<b>${name}</b>
        <small>${esc(say(providerState(key)))} · ${/Signed in|Connected/.test(providerState(key))?tr`Ask the controller to check the model`:tr`Waiting for a check. No work before that`}</small></button>`).join(""));
  panel.querySelectorAll("[data-worker]").forEach(b=>b.onclick=()=>propose(s,tr`Please open a new ${b.dataset.worker} worker for this task: `));
  panel.querySelectorAll("[data-model]").forEach(b=>b.onclick=()=>{
    const id=uid();
    temps.set(id,{id,space:s,model:b.dataset.model,title:tr`New consult`,messages:[],draft:"",status:tr`No assistant in use`});
    go("consult/"+s+"/"+id);
  });
}
async function release(t){
  if(t.busy||t.uncertain)throw new Error(tr`A chat that is working or needs checking cannot be closed`);
  if(t.started){
    const state=await post(t.space,{op:"release",room:t.id},"consult");
    if(state.state!=="closed")throw new Error(tr`Release to be checked`);
  }
  t.archived=t.closed=true;t.status=t.started?tr`Released`:tr`No assistant in use`;t.updated=Date.now()/1000;rail();
}
function consult(t){
  if(!t||t.space!==space)throw new Error(tr`This quick consult is no longer on this page.`);
  topic(t.title,t.model+" · "+t.status,tr`Read-only consult. The text stays on this page, and the controller cannot see it.`,t.model,()=>{
    const root=menu(tr`This consult`+" · "+t.id.slice(0,8),`<small>${esc(t.model)} · ${esc(t.status)} · ${when(t.updated)}</small>
      <button class="option" id="archiveTemp">${t.archived?tr`Restore entry`:tr`Archive and release`}</button>
      <button class="option" id="exportTemp">${tr`Export local entry`}</button>`);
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
      sheet.close();rail();consult(t);
    });
    return root;
  });
  const thread=t.messages.map(m=>`<article>${face(m.sender,"consult/"+t.space+"/"+t.id)}<div><b>${esc(m.sender)}</b><p>${esc(m.text)}</p></div></article>`).join("");
  view.innerHTML=`<div class="stream"><div id="flow">${t.started?`<small>${tr`Consult ${t.id.slice(0,8)}`} · ${when(t.created)} · ${esc(t.status)}</small>`:""}
   ${thread||empty(t.started?tr`Only a local entry was kept. The text was not saved.`:tr`Type the first line to start a quick consult. No assistant assigned yet.`)}</div></div>
   <div id="dock"><div id="actions" class="row">${!t.busy&&!t.closed?('<button class="soft" id="promote">'+tr`Give to the controller`+"</button>"):""}<small>${esc(t.status)} · ${tr`read-only consult`}</small></div>
   ${t.closed?"":`<form id="compose"><textarea required rows="1" id="draft" maxlength="4000" placeholder="${tr`Read-only consult…`}">${esc(t.draft)}</textarea><button class="primary" id="send" ${t.busy?"disabled":""}>${tr`Send`}</button></form>`}</div>`;
  $("#flow").scrollTop=$("#flow").scrollHeight;
  if($("#promote"))$("#promote").onclick=()=>{
    const topic=(t.messages[0]?.text||t.draft).trim().split("\n")[0];
    if(topic)propose(t.space,tr`Please take care of this: ${topic}`);else go(chatPath(t.space));
  };
  const text=$("#draft");
  if(!text)return;
  text.oninput=()=>t.draft=text.value;
  $("#compose").onsubmit=guarded(async e=>{
    e.preventDefault();
    if(!t.draft.trim()||t.busy||t.closed)return;
    t.busy=t.started=true;t.status=tr`Consulting`;t.updated=Date.now()/1000;t.created||=t.updated;
    const message=t.draft.trim();
    if(!t.messages.length)t.title=message.split("\n")[0].slice(0,45);
    const request=t.request||=uid();
    t.messages.push({sender:tr`You`,text:message});
    t.draft="";consult(t);rail();
    try{
      const {ticket}=await post(t.space,{renew:true},"status");
      const reply=await post(t.space,{op:"ask",ticket,room:t.id,model:t.model,text:message,request},"consult");
      t.messages.push({sender:reply.model,text:reply.text});
      t.status=tr`Answered`;t.request=null;
    }catch(err){
      t.status=err.message||tr`Confirmation to be checked`;t.uncertain=true;
      t.closed=true;
      toast(t.status);
    }finally{
      t.busy=false;t.updated=Date.now()/1000;rail();
      if(current==="consult/"+t.space+"/"+t.id)consult(t);
    }
  });
}
const former=path=>scopes.find(s=>pages[s].old===path);
function normalize(){
  const [key,a,b]=location.hash.slice(1).split("/");
  if(key==="chat"||!key)return chatPath(scopes.includes(a)||agents.has(a)?a:"host");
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
function go(path){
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
  const mic=form.querySelector("#mic"),send=form.querySelector("[type=submit]"),text=form.querySelector("textarea");
  mic.setAttribute("aria-label",tr`Voice input`);
  send.setAttribute("aria-label",tr`Send`);
  row.className="u-input";
  row.innerHTML=`<button class="moreTools" type="button" aria-label="${tr`Add files or pictures`}" title="${tr`Add files or pictures. Any format works, and you can also drag them in or paste`}">${icon("plus")}</button>
    <button class="receiver" type="button" aria-expanded="false" aria-label="${tr`${agent?agent.title:tr`${projects[s]} controller`}, open input options`}" title="${esc(agent?agent.title:tr`${projects[s]} controller`)} · ${tr`click to choose ${agent?.ai?tr`the picture size`:tr`the model, reasoning effort and picture size`}`}">${chatFace(s)}${icon("down")}</button>`;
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
  text.addEventListener("input",()=>{
    // Measured beside the buttons first, so the layout never flips back and forth. The style sheet holds the limit.
    // Three lines at full width never fit there. Then the width stays, or a long text jumps away from where somebody types.
    text.style.height="auto";
    if(!row.classList.contains("long")||text.scrollHeight<70){
      row.classList.remove("long");
      if(text.scrollHeight>40)row.classList.add("long");
    }
    text.style.height=Math.max(36,text.scrollHeight)+"px";
    if(text.selectionStart===text.value.length)text.scrollTop=text.scrollHeight;
  });
  row.append(text,...promptSwitch(),mic,send);
  form.prepend(extra);
  form.append(row);
  try{
    const draft=sessionStorage.getItem(kept(s));
    if(draft&&!text.value){text.value=draft;text.dispatchEvent(new Event("input"));}
    sessionStorage.removeItem(kept(s));
  }catch{/* Private window: nothing was kept. */}
}
// Reload like the browser's own button, which a full screen or an installed window does not have.
const kept=s=>HUB+"-draft-"+s;
let loaded="",touched=Date.now();
const talks=[...scopes,...agents.keys()],unsent=()=>talks.map(s=>chat(s));
function blocked(word=tr`Refresh`){
  if(view.querySelector(".dc-mic[aria-pressed=true]")||unsent().some(root=>root.querySelector("#mic")?.getAttribute("aria-pressed")==="true"))return tr`Recording. Tap the microphone to stop first.`;
  if(unsent().some(root=>root.querySelector(".composer textarea")?.readOnly))return tr`A message is being sent. Wait a moment, then ${lower(word)}.`;
  if(unsent().some(root=>root.querySelector(".attachment-tray")?.childElementCount))return tr`There are attachments you have not sent. Send or remove them, then ${lower(word)}.`;
  return "";
}
// Unsent words go into the memory of this tab.
function keepDrafts(){
  for(const s of talks){
    // A chat not opened since the last load gets its kept draft here first, or this would delete it.
    const text=prepare(s).querySelector(".composer textarea");
    try{if(text.value)sessionStorage.setItem(kept(s),text.value);else sessionStorage.removeItem(kept(s));}
    catch{if(text.value){toast(tr`This window cannot keep unsent text. Please send it before you refresh.`);return false;}}
  }
  return true;
}
function reload(){if(keepDrafts())location.reload();}
// Before a refresh by hand, and before the Windows program restarts into its new version.
async function settle(word){
  const reason=blocked(word);
  if(reason){toast(reason);return false;}
  if([...temps.values()].some(t=>t.messages.length)&&!confirm(tr`Quick consults exist only on this page and are gone once you ${lower(word)}. Do you still want to ${lower(word)}?`))return false;
  if(editor&&!await editor.flush())return false;
  return keepDrafts();
}
async function reloadByHand(){if(await settle(tr`Refresh`))location.reload();}
// A new version of the page loads itself once the owner has paused and nothing can be lost.
function follow(build){
  if(!build)return;
  loaded||=build;
  const old=build!==loaded,button=$("#refresh");
  button.classList.toggle("outdated",old);
  button.title=old?tr`New version available, click to update`:tr`Refresh`;
  if(old&&Date.now()-touched>45000&&!blocked()&&!editor&&!$("dialog[open]")&&![...temps.values()].some(t=>t.messages.length))reload();
}
for(const kind of ["keydown","pointerdown","wheel"])addEventListener(kind,()=>{touched=Date.now();},{passive:true,capture:true});
function prepare(s){
  const root=chat(s);
  decorateComposer(root,s);
  return root;
}
const floating=startFloating({prepare,quote,go,toast,
  portrait:chatFace});
// Add one line to a chat's draft without sending it. With now, the owner goes on speaking or typing behind it.
function quote(s,line,now){
  const text=prepare(s).querySelector(".composer textarea");
  if(text.readOnly||text.value.length+line.length+1>text.maxLength)return false;
  // A running dictation puts the line between the words before and after it.
  if(text.dispatchEvent(new CustomEvent("quote",{detail:line,cancelable:true}))){
    text.value+=(text.value&&!text.value.endsWith("\n")?"\n":"")+line;
    text.dispatchEvent(new Event("input"));
  }
  if(now)floating.talk(s);
  return true;
}
// The settings lie over a page and have no page of their own.
async function settingsHere(){
  history.replaceState(null,"","#"+(current||chatPath(space)));
  if(!current)await route();
  await initial;
  settings();
}
async function route(){
  if(location.hash==="#settings")return settingsHere();
  const n=++epoch,next=normalize();
  if(editor){
    if(!await editor.flush()){
      if(n===epoch)history.replaceState(null,"","#"+current);
      return;
    }
    if(n!==epoch)return;
    editor=null;
  }
  const old=view.querySelector(".workspace,.dialogue,#flow");
  if(old&&current)positions.set(current,old.scrollTop);
  if(["task","chat","consult"].includes(current.split("/")[0]))previous=current;
  const [key,a,b,c]=next.split("/");
  const agent=key==="chat"&&agents.get(a);
  const s=agent?agent.parent:["task","tool","chat","consult","pictures","brief"].includes(key)?a:["briefing","tasks"].includes(key)?space:"host";
  if(!scopes.includes(s)){go("chat/host");return;}
  if(space!==s)$("#find").value="";
  current=next;space=s;card=null;
  try{sessionStorage.setItem(LAST,s);}catch{/* Private window. */}
  // Tasks, reports and the tools of the server keep the picture of the workspace.
  background(s,agent||key==="chat"?next:key==="pictures"?"pictures/"+a:key==="tool"&&s!=="host"?["tool",a,b].join("/"):"");
  $("#notice").textContent="";
  if($("#viewer").open)$("#viewer").close();
  dispose(view);view.replaceChildren();
  floating.page(next,s);
  rail();
  const rerender=()=>{if(current===next)return route();};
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
      topic(agent.title,agent.ai?tr`Connected by ${projects[agent.parent]} itself`+" · "+agentFor(a):tr`Permanent agent`+" · "+agentFor(a),agent.about,agentFor(a));noted(a);
      const root=chat(a);
      decorateComposer(root,a);
      view.append(root);
    }else if(key==="chat"){
      topic(tr`${projects[s]} controller`,tr`Permanent controller`+" · "+agentFor(s),summary,agentFor(s));noted(s);
      const root=chat(s);
      decorateComposer(root,s);
      view.append(root);
      const receipts=(data?.pending||[]).length;
      if(receipts)$("#notice").textContent=tr`${receipts} ${many(receipts,"request","requests")} waiting to be logged by the project`;
    }else if(key==="briefing"){
      topic(tabName(a),a==="decide"?tr`Every question and choice in one place`:tr`All workspaces`,summary,"");
      $("#topic .topic-name").insertAdjacentHTML("afterbegin",jump(previous,tr`← Back`,"back"));
      const root=await reportsPage({tab:a,only:b,entry:c,projects,states,toast,issues:dashboard?.issues||[],
        unread:(n,by)=>recount("reports",n,by),
        decide:{post,native:permits,openNative:()=>$("#decisions").showModal(),waiting:(n,by)=>recount("asks",n,by),
          agent:seat=>agents.has(seat)?" · "+agents.get(seat).title:""}});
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
        seen:()=>{if(store[s]?.pictures)store[s].pictures.fresh=false;rail();},
        home:{away:()=>store[s]?.pictures?.away,put:away=>putAway(s,away)}});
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
      const result=s==="host"?await hostView(bodyKey,a,rerender,toast,propose):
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
    if(n===epoch&&!agent&&!["task","consult","brief"].includes(key))panelBrief(s);
    if(n===epoch&&positions.has(next)&&!(key==="briefing"&&c))requestAnimationFrame(()=>{
      const box=view.querySelector(".workspace,.dialogue,#flow");
      if(n===epoch&&box)box.scrollTop=positions.get(next);
    });
  }catch(err){
    if(n===epoch)view.innerHTML=empty(err.message||tr`Cannot be read right now`)+jump(chatPath(s),tr`Back to the controller`);
  }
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
    $("#topic .meta span").textContent=(tr`Permanent controller`+" · "+who);
    document.body.dataset.model=avatar(who)||"";
  }
  for(const el of faces)if(el)el.outerHTML=chatFace(s);
  if(s===space)rail();
});
document.addEventListener("duty",e=>shiftDialog(e.detail,{modal,sheet,panel,toast,guarded}).catch(report));
for(const b of document.querySelectorAll("[data-new-project]"))b.onclick=()=>{sidebar(false);newProject({modal,sheet,panel,toast,guarded}).catch(report);};
document.addEventListener("click",e=>{
  const image=e.target.closest("[data-thumb]");
  if(image&&image.closest(".u-row")){
    const [s,id,pin]=image.dataset.thumb.split("/");
    go("task/"+s+"/"+id+"/"+pin);return;
  }
  const el=e.target.closest("[data-go]");
  if(el)go(el.dataset.go);
});
pushable($("#hosted"),{row:".putaway",busy:on=>{pushing=on;},done:s=>putAway(s)});
$("#menu").onclick=()=>narrow.matches?sidebar(true):keep(!main.classList.contains("noList"));
let saved;
try{saved=localStorage.getItem(HUB+"-rail");}catch{/* Use the default. */}
// An upright screen gives its width to the conversation unless the owner opened the list.
fold(saved?saved==="shut":!narrow.matches&&matchMedia("(orientation:portrait)").matches);
$("#searchOpen").onclick=()=>search($(".find").hidden);
narrow.onchange=()=>{main.classList.remove("showList");fold(main.classList.contains("noList"));};
$("#closeRail").onclick=$("#cover").onclick=()=>sidebar(false);
$("#home").onclick=()=>go(chatPath(space));
$("#briefs").onclick=()=>go("briefing");
$("#pendingButton").onclick=()=>go("briefing/decide");
$("#manager").onclick=settings;
// A file dropped beside the chat must not replace the page.
for(const kind of ["dragover","drop"])addEventListener(kind,e=>{if(e.dataTransfer?.types.includes("Files"))e.preventDefault();});
$("#find").oninput=rail;
$("#shut").onclick=()=>briefPanel(false);
$("#pin").onclick=()=>{pinned=!pinned;briefPanel(true);};
$("#close").onclick=()=>sheet.close();
$("#create").onclick=guarded(chooseAgent);
$("#refresh").onclick=guarded(reloadByHand);
startDesktop({settle,toast,keep:keepDrafts,waits:()=>blocked(tr`Update`)||(editor?.pending()?tr`Something is not saved yet. Save it before you update.`:"")});
document.addEventListener("keydown",e=>{
  if((e.metaKey||e.ctrlKey)&&e.key.toLowerCase()==="k"&&!$("dialog[open]")){
    e.preventDefault();sidebar(true);search(true);
  }
  if(e.key==="Escape"){if(document.activeElement===$("#find"))search(false);sidebar(false);briefPanel(false);}
});
document.addEventListener("workstatus",status);
// Another width, another number, another workspace or a font that arrived late: measure again, outside of the observer's own round.
const watchBar=new ResizeObserver(()=>requestAnimationFrame(fitBar));
for(const part of ["body>header","header .workspaces","#switch","#recent","#hardware","#connections","header .tools"])watchBar.observe($(part));
fitBar();
window.addEventListener("beforeunload",e=>{if(editor?.pending()){e.preventDefault();e.returnValue="";}});
window.addEventListener("hashchange",route);
window.addEventListener("pagehide",()=>{dispose(view);if($("#viewer").open)$("#viewer").close();});
startChats();
startOverview(go);
document.addEventListener("helpers",rail);
startBackgrounds(scopes);
const initial=refresh();
if(location.pathname.startsWith("/studio")){
  const old=former("/studio"),hash=location.hash||(old?"#chat/"+old:""),route=pages[old]?.routes?.[hash.slice(1)];
  history.replaceState(null,"","/ultra"+(route?"#"+toolPath(old,route):hash));
}else if(former("/tasks")&&location.pathname==="/tasks"&&/^#[A-Za-z0-9_-]{1,30}$/.test(location.hash)){
  history.replaceState(null,"","/ultra#task/"+former("/tasks")+"/"+location.hash.slice(1));
}
if(normalize().startsWith("chat/"))route();
else initial.then(()=>{if(!current)route();});
setInterval(()=>{tick();status();},5000);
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
document.addEventListener("visibilitychange",pulse);
setInterval(async()=>{
  if(document.hidden)return;
  await refresh();
  for(const t of temps.values()){
    if(!t.started||t.busy||t.archived||t.closed)continue;
    try{
      const state=await post(t.space,{op:"status",room:t.id},"consult");
      if(["closed","absent"].includes(state.state)&&!t.busy){
        t.closed=true;t.status=state.state==="closed"?tr`Released`:tr`Original subscription to be checked`;
        if(current==="consult/"+t.space+"/"+t.id)consult(t);
        rail();
      }
    }catch{}
  }
},60000);
document.documentElement.dataset.ready="1";
try{if(sessionStorage.getItem(REOPEN)){sessionStorage.removeItem(REOPEN);initial.then(settings);}}catch{/* Nothing was kept. */}
