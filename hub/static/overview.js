// Tasks: where every project stands. One card per workspace, and its task list one tap further. Read-only.
import {serverNow} from "./clock.js";
import {many,say,starter,tr} from "./lang.js";
import {searchFor,api,age,esc,scrollStrip,when} from "./ui.js";
import {decisionCounts} from "./attention.js";
import {face} from "./faces.js";
import {sayThis} from "./floating.js";
import {reportLinks} from "./reports.js";
import {controllerStatus} from "./rules.js";
import {providers,targets} from "./targets.js";
import {alsoCalled,inChinese,toRead} from "./shown.js";

const titles=Object.fromEntries(targets.filter(t=>t.kind==="controller").map(t=>[t.id,t.title]));
const short=Object.fromEntries(targets.filter(t=>t.short).map(t=>[t.id,t.short]));
document.addEventListener("joined",({detail:t})=>{if(t.kind==="controller")titles[t.id]=t.title;});
const PERIOD=20000,OLD=600,FEW=10;
// The state in the bar and in a task row, and the groups of the list.
const states={done:tr`Done`,working:tr`In progress`,quiet:tr`Quiet`,review:tr`In review`,queued:tr`Queued`,yours:tr`Waiting for you`,blocked:tr`Blocked`,paused:tr`Paused`,dropped:tr`Dropped`};
// The list of the host is its controller's own: a task there is not begun.
const own={...states,queued:tr`To do`};
const named=(space,kind)=>(space==="host"?own:states)[kind];
const groups=[["working",tr`In progress`],["yours",tr`Waiting for you`],["quiet",tr`Marked in progress, but quiet`],["blocked",tr`Blocked`],["review",tr`In review`],["waiting",tr`Queued and paused`],["done",tr`Just finished`],["dropped",tr`Dropped`]];
const ownGroups={waiting:tr`To do`};
// A task that waits for the owner with a question stands there, also while somebody works on it.
const inGroup=t=>t.ask?"yours":["queued","paused"].includes(t.group)?"waiting":t.group;
const live={active:tr`Controller busy`,idle:tr`Controller idle`,offline:tr`Controller offline`};
const makers=Object.fromEntries(providers.flatMap(p=>[[p.maker,p.name],[p.id,p.name]]));

const lists={},opened=new Set(),drawn=new WeakMap();
let summary=null,failed="",query="",page=null,open=()=>{};
// A lost connection keeps the last numbers for ten minutes, then they leave the button and the left list.
const fresh=()=>!!summary&&seconds()-summary.at>=-30&&seconds()-summary.at<OLD;

const seconds=()=>serverNow()/1000;
const past=at=>{const n=seconds()-at;return n>=-30&&n<60?tr`just now`:age(at);};
// What a moment stands for. The page writes it anew as time passes.
const after={"":x=>x,start:x=>tr`started ${x}`,sign:x=>tr`last active ${x}`,was:x=>tr`last active ${x}`,done:x=>tr`finished ${x}`,begin:x=>tr`started ${x}`,end:x=>tr`ended ${x}`,
  change:x=>tr`changed ${x}`,said:x=>tr`said this ${x}`};
const ago=(at,kind="")=>`<time data-ago="${esc(at)}" data-after="${kind}" title="${esc(when(at))}"></time>`;
const go=(path,html,cls="",key="")=>`<button type="button" class="${cls}" data-go="${esc(path)}"${key?` data-key="${esc(key)}"`:""}>${html}</button>`;
const boards=()=>(summary?.spaces||[]).filter(s=>s.space!=="host").map(s=>s.space);
export function who(owner=""){
  if(owner==="host")return tr`The controller itself`;
  const [maker,role]=owner.split(":");
  return owner?[makers[maker]||maker,role].filter(Boolean).join(" · "):tr`not assigned yet`;
}
// Some workers leave no events on purpose. Then only their window, service or helper shows that they run.
const running={window:tr`its window is open`,service:tr`its process is running`,thread:tr`Codex is working on it`,agent:tr`its agent is open`,seat:tr`Controller busy`,"unsure window":tr`a window is open, unclear for which task`,
  "unsure agent":tr`an agent is open, unclear for which task`,"unsure seat":tr`the controller is busy, unclear with which task`};
// Who works right now, with which model and which effort. The controllers choose it, the page only shows it.
const efforts={none:say("Off"),minimal:tr`Minimal`,low:tr`Low`,medium:tr`Medium`,high:tr`High`,xhigh:tr`Very high`,max:tr`Max`,ultra:tr`Max`},CREW=6;
const model=r=>r.model?(r.usual?.includes("model")?tr`Default`+" ":"")+r.model:tr`model not reported`;
const effort=(r,word=tr`Effort:`+" ")=>`<i class="ov-effort" data-level="${esc(r.effort||"")}"${r.usual?.includes("effort")?` title="${r.ai==="codex"?tr`Not stated at the start. This is the default of Codex on this computer`:tr`Not stated at the start. It works at the same level as its controller`}"`:""}>${word}${efforts[r.effort]||tr`not stated`}</i>`;
const tally=c=>{
  const levels={};
  for(const [k,n] of Object.entries(c.efforts)){const word=efforts[k]||tr`not stated`;levels[word]=(levels[word]||0)+n;}
  const gaps=[c.partial&&tr`The worker list is incomplete`,c.unknown&&tr`Activity unknown for ${c.unknown}`,
    c.other&&tr`${c.other} other active Codex ${many(c.other,"turn has","turns have")} no worker match`,c.omitted&&tr`${c.omitted} more ${many(c.omitted,"agent","agents")} omitted`].filter(Boolean);
  return [c.total?tr`${c.total} working`:!gaps.length&&!c.told&&tr`Nobody is working`,...gaps,...Object.entries(c.ais).map(([k,n])=>(makers[k]||tr`Other`)+" "+n),
    c.total&&tr`Effort:`+" "+Object.entries(levels).map(([k,n])=>k+" "+n).join(tr`, `),c.told&&tr`${c.told} seen only on the task board`,c.idle&&tr`${c.idle} open but idle`].filter(Boolean).join(" · ");
};
// One line in the left list. It leads to the page of the workspace.
export function crewLine(space,icon){
  const c=fresh()?summary.spaces.find(s=>s.space===space)?.crew:null;
  // When the helpers listed right below are all of them, the number says nothing new.
  return c?.total&&(c.total>helping(space)||c.omitted||c.rows.some(r=>!(r.helper||r.unknown||r.idle||r.told)))?`<button type="button" class="side-action" data-crew data-go="tasks/${esc(space)}" title="${esc(tally(c))}">${icon("list")}${tr`Working now`}<span class="push">${c.total}</span></button>`:"";
}
// The start is the only sign so far when nothing followed it.
const signs=kind=>t=>[t.started&&ago(t.started,"start"),running[t.open],!t.silent&&!(t.at-t.started<60)&&ago(t.at,kind)];
const about={working:signs("sign"),quiet:signs("was"),done:t=>[ago(t.at,"done")]};

// Agents helping now: who a controller has opened in its own session. On its card, and below it in the left list.
const HELPERS=document.documentElement.dataset.hub+"-helpers",folds=new Set((()=>{try{return JSON.parse(localStorage.getItem(HELPERS))||[];}catch{return [];}})());
const help=seat=>fresh()?summary.helpers?.[seat]:null;
const helpHead=h=>h.running?[tr`Agents helping now`,h.running]:[tr`Agents that helped in the last 24 hours`,h.total];
const helpState=r=>r.ended?["done",tr`Ended`]:r.sign&&seconds()-r.sign>=-30&&seconds()-r.sign<OLD?["working",tr`Busy`]:["quiet",tr`Quiet`];
const spaceOf=seat=>targets.find(t=>t.id===seat)?.parent||seat;
// First what the helper works on, then who it is. One with several tasks opens the list.
function helper(seat,r,time){
  const [state,word]=helpState(r),[first,...others]=r.tasks,name=r.title?toRead(r.title,seat):tr`Unnamed agent`,space=spaceOf(seat);
  const facts=[first&&name,time(r.since,"begin"),r.ended?time(r.ended,"end"):r.sign?time(r.sign,"sign"):tr`no recorded activity`,!r.ended&&esc(model(r)),!r.ended&&effort(r)].filter(Boolean);
  const html=`<span class="ov-what"><b>${first?toRead(first.title,seat)+(others.length?tr`, ${others.length+1} tasks in all`:""):name}</b><small>${facts.map(f=>`<span>${f}</span>`).join("")}</small></span><i class="ov-state" data-state="${state}">${word}</i>`;
  return first?go(others.length?"tasks/"+space:`task/${space}/${first.id}`,html,"ov-helper"):`<div class="ov-helper">${html}</div>`;
}
const omitted=n=>n>0?`<p class="ov-rest">${tr`${n} more ${many(n,"agent","agents")} omitted`}</p>`:"";
const activeHelpers=h=>h.rows.filter(r=>!r.ended).sort((a,b)=>(helpState(a)[0]==="working")-(helpState(b)[0]==="working"));
function helperRows(seat,h,time,all){
  const old=h.rows.filter(r=>r.ended),now=activeHelpers(h);
  return (now.map(r=>helper(seat,r,time)).join("")+(now.length&&old.length?`<button type="button" class="ov-older" data-older="${esc(seat)}" aria-expanded="${all}">${all?tr`Show less`:tr`${old.length} that ended earlier`}</button>`:"")+(all||!now.length?old.map(r=>helper(seat,r,time)).join(""):""))+omitted(h.total-h.rows.length)+'<p class="ov-rest">'+tr`They only answer to the controller, so you cannot talk to them here. Tell the controller instead.`+"</p>";
}
// In the left list each one that works is a small card: who, how it goes, and below that its task. The rest is in the tooltip.
// Whoever has gone quiet stands first. The finished ones lie behind one line.
const span=at=>past(at).replace(/\u524d$| ago$/,"");
function aide(seat,r){
  const [state]=helpState(r),{tasks}=r,name=r.title||tr`Unnamed agent`,fresh=seconds()-r.since<60,space=spaceOf(seat);
  const word=r.ended?past(r.ended):state==="working"?fresh?tr`just started`:tr`Busy ${span(r.since)}`:r.sign?tr`quiet ${span(r.sign)}`:tr`Quiet`;
  const plain=text=>inChinese(text,seat)||text,more=[plain(name)+" · "+helpState(r)[1],...tasks.map(t=>plain(t.title)),!r.ended&&[model(r),tr`Effort:`+" "+(efforts[r.effort]||tr`not stated`)].join(" · "),[after.begin(past(r.since)),r.ended?after.end(past(r.ended)):r.sign?after.sign(past(r.sign)):tr`no recorded activity`].join(tr`, `)].filter(Boolean).join("\n");
  const html=`<span class="aide-who"><i class="live" data-live="${state}"></i><b class="fade">${toRead(name,seat)}</b><span class="aide-state">${esc(word)}</span></span>${
    tasks.length?`<small><span class="fade">${toRead(tasks[0].title,seat)}</span>${tasks.length>1?`<span>${tr`${tasks.length} ${many(tasks.length,"task","tasks")}`}</span>`:""}</small>`:""}`;
  const settings=r.ended||!(r.model||r.effort)?"":`<small>${esc(model(r))} · ${efforts[r.effort]||tr`not stated`}</small>`;
  const start=`class="aide" data-state="${state}" title="${esc(more)}"`;
  return tasks.length?`<button type="button" ${start} data-go="${esc(tasks.length>1?"tasks/"+space:`task/${space}/${tasks[0].id}`)}">${html}${settings}</button>`:`<div ${start}>${html}${settings}</div>`;
}
export const helping=seat=>help(seat)?.running||0;
export const showHelpers=seat=>folds.delete(seat);
export function helpersBox(seat,icon){
  const h=help(seat);
  if(!h)return "";
  const now=activeHelpers(h),gone=h.total-h.running;
  const on=!folds.has(seat),all=opened.has("older/"+seat);
  const line=(what,name,count,open,cls)=>`<button type="button" class="side-action folder ${cls}" ${what}="${esc(seat)}" aria-expanded="${open}" title="${tr`They only answer to the controller, so you cannot talk to them here. Tell the controller instead.`}">${name}<span class="push">${count}</span>${icon(open?"down":"right")}</button>`;
  const ended=gone?line("data-older",now.length?tr`Ended`:icon("agent")+tr`Agents that helped in the last 24 hours`,gone,all,now.length?"aide-ended":"ov-helpers")+
    (all?`<div class="aides ended" data-aides="older/${esc(seat)}">${h.rows.filter(r=>r.ended).map(r=>aide(seat,r)).join("")}${omitted(gone-h.rows.length+now.length)}</div>`:""):"";
  if(!now.length)return ended;
  return line("data-helpers",icon("agent")+tr`Agents helping now`,h.running,on,"ov-helpers")+(on?`<div class="aides" data-aides="${esc(seat)}">${now.map(r=>aide(seat,r)).join("")}${omitted(h.running-now.length)}</div>${ended}`:"");
}

function mark(){
  const count=document.querySelector("#tasksCount"),button=document.querySelector("#tasksButton");
  // The number is the agents at work, the same as below each workspace in the left list. Two of them can share a task.
  const number=fresh()?summary.agents||"":"–";
  if(count.textContent!==String(number))count.textContent=number;
  const title=fresh()?`${tr`Tasks`} · ${tr`${summary.agents} ${many(summary.agents,"agent","agents")} at work`} · ${tr`${summary.working} in progress`}`:(tr`Tasks`+" · "+tr`Cannot be read right now`);
  if(button.title!==title){button.title=title;button.setAttribute("aria-label",title);}
}

let turn=0,received=0;
let asked=0;
const answered={};
async function list(space){
  const old=lists[space],n=++asked;
  let next;
  try{
    next=await api("overview/"+space+(old?.stamp?"/"+old.stamp:""));
    if(next.same)next={...old,at:next.at,failed:""};
  }catch(err){next={...old,space,failed:err.message};}
  // A slow answer must not replace that of a later request.
  if(n<answered[space])return;
  answered[space]=n;lists[space]=next;
}
const side=()=>JSON.stringify(fresh()?[summary.helpers,summary.spaces.map(s=>s.crew&&tally(s.crew))]:null);
let sided="null";  // What the left list shows.
async function refresh(){
  if(document.hidden)return;
  // A poll can take more than PERIOD. Only a newer answer can make this answer too late.
  const n=++turn,base=summary;
  try{
    const next=await api("overview","GET",null,base?.stamp?{"X-Have":base.stamp}:{});
    if(n<received)return;
    summary=next.same?{...base,at:next.at}:next;
    failed="";
  }catch(err){if(n<received)return;failed=err.message||tr`Could not load`;}
  received=n;
  const now=side();
  if(now!==sided){sided=now;document.dispatchEvent(new Event("helpers"));}
  if(page?.root.isConnected)await Promise.all(page.wanted().map(list));
  mark();
  if(page?.root.isConnected)page.draw();
}
export function startOverview(go){
  open=go;
  document.querySelector("#tasksButton").onclick=()=>{query="";open("tasks");};
  setInterval(()=>{if(!document.hidden){mark();refresh();}},PERIOD);
  document.addEventListener("visibilitychange",refresh);
  document.querySelector("#hosted").addEventListener("click",e=>{
    // The page opens after this. Then its list of workers comes to the top.
    if(e.target.closest("[data-crew]"))setTimeout(()=>page?.root.querySelector("[data-group=working]")?.scrollIntoView({block:"start"}),80);
    const box=e.target.closest("[data-helpers],[data-older]");
    if(!box)return;
    const {helpers:seat,older}=box.dataset,[set,id]=seat?[folds,seat]:[opened,"older/"+older];
    set.has(id)?set.delete(id):set.add(id);
    if(seat)try{localStorage.setItem(HELPERS,JSON.stringify([...folds]));}catch{/* Private window. */}
    document.dispatchEvent(new Event("helpers"));
    document.querySelector(`#hosted [data-${seat?"helpers":"older"}="${seat||older}"]`)?.focus();
  });
  document.addEventListener("translated",()=>{if(query&&page?.root.isConnected)page.draw();});
  document.addEventListener("workstatus",()=>{if(page?.root.isConnected&&summary)page.draw();});
  refresh();
}

// Replace only the parts whose content changed, so the scroll position, the focus and the opened groups stay.
function patch(body,parts){
  const box=body.parentElement,scrolled=box.scrollTop>0,top=scrolled&&box.getBoundingClientRect().top;
  const first=scrolled&&[...body.querySelectorAll("[data-key]")].find(n=>!n.querySelector("[data-key]")&&n.getBoundingClientRect().bottom>top);
  const at=first&&first.getBoundingClientRect().top,held=document.activeElement?.closest?.(".ov-body [data-key]")?.dataset.key;
  const old=new Map([...body.children].map(n=>[n.dataset.key,n]));
  parts.forEach(({key,cls,space,html,path},i)=>{
    const node=old.get(key)||document.createElement("section");
    old.delete(key);
    node.className=cls;node.dataset.key=key;
    if(space)node.dataset.space=space;
    if(path)node.dataset.path=path;
    if(drawn.get(node)!==html){node.innerHTML=html;drawn.set(node,html);}
    if(body.children[i]!==node)body.insertBefore(node,body.children[i]||null);
  });
  for(const node of old.values())node.remove();
  for(const t of body.querySelectorAll("[data-ago]")){
    const text=after[t.dataset.after](past(Number(t.dataset.ago)));
    if(t.textContent!==text)t.textContent=text;
  }
  for(const part of body.querySelectorAll(".ov-bar [data-n]"))if(part.style.flexGrow!==part.dataset.n)part.style.flexGrow=part.dataset.n;
  const find=key=>key&&[...body.querySelectorAll("[data-key]")].find(n=>n.dataset.key===key);
  if(held&&!body.contains(document.activeElement))find(held)?.focus({preventScroll:true});
  const same=first&&find(first.dataset.key),moved=same?same.getBoundingClientRect().top-at:0;
  if(Math.abs(moved)>=1)box.scrollTop+=moved;
}

export function tasksPage(asked,icon){
  const space=Object.hasOwn(titles,asked)?asked:"";
  const root=document.createElement("div");
  root.className="workspace ov-page";
  const tabs=["",...Object.keys(titles).filter(s=>s!=="host"),"host"];
  root.innerHTML=`<div class="ov-tools"><div class="ov-filter" role="group" aria-label="${tr`Show only one workspace`}">${tabs.map(s=>
      `<button type="button" data-go="tasks${s&&"/"+s}" data-space="${s||"all"}" aria-pressed="${s===space}">${s?`<span class="full">${esc(titles[s])}</span><span class="short">${esc(short[s]||titles[s])}</span>`:tr`Overview`}</button>`).join("")}</div>
    <button type="button" class="soft" data-go="tasks/sessions">${tr`Sessions →`}</button><label class="ov-find">${icon("search")}<input type="search" placeholder="${tr`Search tasks, ids or people`}" aria-label="${tr`Search tasks, ids or people`}" autocomplete="off"></label></div>
    <div class="ov-body"></div>`;
  const body=root.querySelector(".ov-body"),find=root.querySelector("input");
  find.value=query;
  let search={};  // Keep this search independent of the sidebar.
  scrollStrip(root.querySelector(".ov-filter"));

  // Both kinds of row: a picture, what it is, who and when, and one quoted line where it matters. That line can be answered at once.
  const row=(path,key,picture,title,facts,quote="",state="")=>go(path,`${picture}<span class="ov-what"><b>${title}</b><small>${
    facts.filter(Boolean).map(f=>`<span>${f}</span>`).join("")}</small>${quote&&`<small class="ov-note">${quote}</small>`}</span>${state}`,"ov-task",key);
  const task=(s,t,part,tag="")=>"note" in t?`<div class="ov-line">${line(s,t,part,tag)}${t.ask?go(`briefing/decide/${s}/${t.ask}`,tr`Decide`,"ov-decide"):""}${sayThis(s,tr`Task “${[t.id,t.title].filter(Boolean).join(" · ")}”: `)}</div>`:line(s,t,part,tag);
  // One line: what the owner should do, or why there is nothing to do yet.
  const reason=(s,t)=>{
    const note=toRead(t.note||"",t.asker||s);
    return t.ask?tr`Needs your decision: ${note}`:t.waits==="answered"?tr`Answered. The controller goes on with it`:t.waits==="later"?tr`You put this off`+(note&&tr`: ${note}`):
      t.waits==="unclear"?tr`The controller has not said clearly what you should do`+(note&&tr`. The task says: ${note}`):note&&tr`Next step: `+note;
  };
  const line=(s,t,part,tag)=>row(`task/${s}/${t.id}`,`${part}/${s}/${t.id}`,face(t.owner,`task/${s}/${t.id}`),
    t.title?toRead(t.title,s):esc(t.id)+'<i class="ov-hidden">'+tr`The title seems to contain a file path, so it is hidden`+"</i>",
    [tag&&`<span class="ov-tag" data-space="${tag}">${esc(short[tag]||titles[tag]||tag)}</span>`,esc(who(t.owner)),part==="list"&&t.title&&esc(t.id),...(about[t.group]?.(t)||[ago(t.at,"change")])],
    "note" in t?reason(s,t):"",`<i class="ov-state" data-state="${t.group}">${named(s,t.group)}</i>`);
  // One worker. The number leads to the task, the dot tells whether there was a sign in the last ten minutes.
  function hand(s,r,part){
    const quiet=r.idle||r.unknown||r.sign&&seconds()-r.sign>=OLD,name=r.helper?r.name?toRead(r.name,r.seat||s):tr`Unnamed agent`:esc(r.name?who(r.name):makers[r.ai]||"");
    const title=r.task?`${r.review?tr`Review: `:""}${r.about||r.title?toRead(r.about||r.title,s):`<i class="ov-hidden">${tr`The title seems to contain a file path, so it is hidden`}</i>`}`:
      r.several?tr`Has ${r.several} tasks, unclear which one is in progress`:r.about?toRead(r.about,s):r.helper||r.name?name:tr`No matching task on the board`;
    const facts=[r.task&&`<b>${esc(r.task)}</b>`,(r.task||r.several||r.about||!r.name&&!r.helper)&&name,esc(model(r)),r.since&&ago(r.since,"start"),
      r.told&&tr`known only from the task board`,r.matched&&tr`matched by the time it started`,r.idle?tr`open, idle`:r.unknown&&tr`Activity unknown`,quiet&&r.sign&&ago(r.sign,"sign"),!r.task&&!r.several&&(r.helper||r.name)&&tr`no matching task`].filter(Boolean);
    const key=[part,s,r.task,r.key].filter(Boolean).join("/"),html=`<span class="ov-face" data-state="${quiet?"quiet":"working"}">${face(r.name?.includes(":")?r.name:makers[r.ai]||"",r.task?`task/${s}/${r.task}`:key)}</span>
      <span class="ov-what"><b>${title}</b><small>${facts.map(f=>`<span>${f}</span>`).join("")}</small></span>${effort(r)}`;
    return r.task?go(`task/${s}/${r.task}`,html,"ov-task",key):`<div class="ov-task" data-key="${esc(key)}">${html}</div>`;
  }
  function crew(s,part,few=Infinity){
    const c=s.crew,id="crew/"+s.space,all=c.rows.length<=few+1||opened.has(id);
    return `<p class="ov-tally">${tally(c)}</p><div class="ov-crew">${c.rows.slice(0,all?Infinity:few).map(r=>hand(s.space,r,part)).join("")}</div>${
      c.rows.length>few+1?`<button type="button" class="ov-more" data-open="${id}">${all?tr`Show only the first ${few}`:tr`Show ${c.rows.length-few} more`}</button>`:""}`;
  }
  const item=(i,part)=>i.kind==="mark"?
    row("briefing/tasks/host/"+i.id.slice(1),part+"/"+i.id,`<span class="portrait">${icon("check")}</span>`,toRead(i.title,"host"),[tr`Marked by the controller`,tr`you ${ago(i.at,"said")}`],i.note?tr`As the controller understood it: ${toRead(i.note,"host")}`:""):
    `<div class="ov-report">${row(i.link||"briefing/reports/host/"+i.id,part+"/"+i.id,`<span class="portrait">${icon("page")}</span>`,toRead(i.title,"host"),[tr`Reports`,ago(i.at)])}${reportLinks(i,"host")}</div>`;
  const noBoard='<p class="ov-by">'+tr`These tasks come from the controller’s own list. Reports of the last 7 days are below.`+"</p>";
  function helpers(s){
    const h=help(s),id="help/"+s;
    if(!h)return "";
    const [name,count]=helpHead(h),on=opened.has(id);
    return `<div class="ov-help"><button type="button" class="ov-fold" data-open="${id}" data-key="${id}" aria-expanded="${on}">${icon(on?"down":"right")}${name}<b>${count}</b></button>${on?helperRows(s,h,ago,opened.has("older/"+s)):""}</div>`;
  }
  const more=(n,shown)=>n>shown?`<p class="ov-rest">${tr`${n-shown} more in the list`}</p>`:"";
  const alive=s=>{const state=controllerStatus(s.space).state,lead=s.crew?.lead;return `<span class="ov-live" data-state="${esc(state)}">${live[state]||tr`Controller status unknown`}</span>${lead?`<span class="ov-lead">${esc(lead.model||makers[lead.ai])} ${effort(lead)}</span>`:""}`;};

  function note(s){
    if(s.space==="host"){
      const last=s.items?.[0];
      return last?`<p class="ov-now">${toRead(last.title,"host")}</p>${last.kind==="mark"?"":reportLinks(last,"host")}<p class="ov-by">${last.kind==="mark"?tr`Latest mark by the controller`:tr`Latest report`} · ${ago(last.at)}</p>`:`<p class="ov-now none">${tr`No reports or marks in the last 7 days.`}</p>`;
    }
    if(!s.now)return `<p class="ov-now none">${tr`The controller has written no update in the last day.`}</p>`;
    return `<p class="ov-now">${toRead(starter(s.now.text)||starter(s.now.next),s.space)}</p>${s.now.text&&s.now.next?`<p class="ov-next"><b>${tr`Next steps`}</b>${toRead(starter(s.now.next),s.space)}</p>`:""}
      <p class="ov-by">${tr`Update from the controller`} · ${ago(s.now.at)}</p>`;
  }
  // The colour follows the state. Every number is written out below the bar.
  function bar(s,jump){
    const kinds=["done","working","quiet","review","queued","yours","blocked","paused"].filter(k=>s.counts[k]);
    if(!kinds.length)return `<p class="ov-by">${s.space==="host"?tr`There are no tasks on the controller’s list yet.`:tr`There are no tasks on the board yet.`}</p>`;
    const name=k=>k==="done"?tr`Done`:k==="quiet"?tr`Marked in progress, but quiet`:named(s.space,k);
    const count=k=>`<i class="ov-dot" data-state="${k}"></i>${name(k)}<b>${s.counts[k]}</b>`;
    return `<div class="ov-bar" role="img" aria-label="${kinds.map(k=>tr`${name(k)}: ${s.counts[k]}`).join(tr`, `)}">${kinds.map(k=>`<i data-n="${s.counts[k]}" data-state="${k}" title="${tr`${name(k)}: ${s.counts[k]}`}"></i>`).join("")}</div>
      <div class="ov-counts">${kinds.map(k=>jump?`<button type="button" data-jump="${inGroup({group:k})}">${count(k)}</button>`:`<span>${count(k)}</span>`).join("")}</div>
      <p class="ov-by">${tr`${s.total} ${many(s.total,"task","tasks")}: finished in the last 7 days, plus everything unfinished`}</p>`;
  }
  function waiting(s){
    const permits=Object.entries(decisionCounts()).reduce((n,[id,count])=>n+(spaceOf(id)===s.space?count:0),0);
    const questions=s.waiting??s.questions,what=[questions&&tr`${questions} ${many(questions,"question","questions")}`,permits&&tr`${permits} permission ${many(permits,"request","requests")}`].filter(Boolean).join(tr`, `);
    return what&&go("briefing/decide/"+s.space,tr`${what} waiting for you →`,"ov-waiting");
  }
  const head=(s,list)=>`<div class="ov-head"><h2>${esc(titles[s.space]||s.space)}</h2>${alive(s)}${list?"":go("tasks/"+s.space,`<span class="full">${tr`See the task list`}</span><span class="short">${tr`List`}</span> →`,"ov-open")}</div>`;
  function card(s){
    const top=head(s)+waiting(s);
    const now=`<div class="wide"><h3>${tr`Who is working on what`}</h3>${crew(s,"now",CREW)}`;
    if(s.problem)return top+`<p class="ov-now none">${esc(say(s.problem))}</p><div class="ov-cols">${now}</div></div>`;
    const part=(name,n,rows,none,cls="")=>`<div class="${cls}"><h3>${name}${n?`<i>${n}</i>`:""}</h3><div class="ov-few">${rows.map(t=>task(s.space,t,name)).join("")||`<p class="ov-none">${none}</p>`}</div>${more(n,rows.length)}</div>`;
    const quiet=s.counts.quiet;
    return top+note(s)+bar(s)+`<div class="ov-cols">${
      now+(quiet?`<p class="ov-rest">${tr`${quiet} more ${many(quiet,"is","are")} marked in progress. ${s.unsure?s.unsure===quiet?tr`Their agents are open, but it is unclear which task they are on`:tr`For ${s.unsure} of them an agent is open, but it is unclear which task it is on. The rest have been quiet`:tr`They have been quiet`}`}</p>`:"")}</div>${
      part(tr`Waiting for you`,s.yours,s.calls,tr`Nothing for you to do.`)}${part(tr`Blocked`,s.stuck,s.stops,tr`None.`)}${part(tr`Finished in the last 24 hours`,s.today,s.finished,tr`None.`,"wide")}</div>${helpers(s.space)}`;
  }

  const hit=(matches,s,t)=>!query||matches([t.id,Number.isInteger(t.ask)?"#"+t.ask:"",t.title,t.owner,who(t.owner),named(s,t.group),titles[s],t.note,alsoCalled(t.title,s,query,search),alsoCalled(t.note,t.asker||s)]);
  function section(key,name,rows,extra=""){
    const id=(space||"all")+"/"+key,all=opened.has(id),shown=all?rows:rows.slice(0,FEW);
    return {key:id,cls:"ov-group",html:`<h2 data-group="${key}">${name}<i>${rows.length}</i></h2>${extra}<div class="ov-rows">${shown.map(([,render])=>render()).join("")}</div>${
      rows.length>FEW?`<button type="button" class="ov-more" data-open="${id}">${all?tr`Show only the first ${FEW}`:tr`Show ${rows.length-FEW} more`}</button>`:""}`};
  }
  function drawList(){
    const matches=searchFor(query);
    const spaces=space?[space]:[...boards(),"host"],parts=[],rows=Object.fromEntries(groups.map(([k])=>[k,[]])),reports=[],marks=[];
    const s=space&&summary?.spaces.find(x=>x.space===space);
    if(s&&!query)parts.push({key:space+"/head",cls:"ov-card open",space,html:head(s,true)+waiting(s)+(s.problem?`<p class="ov-now none">${esc(say(s.problem))}</p>`:note(s)+bar(s,true)+(space==="host"?noBoard+`<div class="ov-links">${go("briefing/reports/host",tr`See all reports`,"soft")}${go("briefing/tasks/host",tr`See requests`,"soft")}</div>`:""))+helpers(space)});
    // The lines of the workers stand for the tasks in work. A search looks through the tasks.
    const crewed=s?.crew&&!query;
    if(crewed)parts.push({key:space+"/working",cls:"ov-group",html:`<h2 data-group="working">${tr`Who is working on what`}</h2>${crew(s,"list")}`});
    for(const name of spaces){
      const data=lists[name];
      if(!data?.stamp){
        parts.push({key:name+"/wait",cls:"ov-group",html:`<p class="empty">${tr`${esc(titles[name]||name)}: ${esc(data?.failed||tr`Loading…`)}`}</p>`});
        continue;
      }
      if(data.failed)parts.push({key:name+"/failed",cls:"ov-group",html:`<p class="gold">${tr`${esc(titles[name]||name)} cannot be read right now. This is the list from ${ago(data.at)}.`}</p>`});
      if(data.problem&&(!space||query||!s?.problem))parts.push({key:name+"/problem",cls:"ov-group",html:`<p class="gold">${tr`${esc(titles[name]||name)}: ${esc(say(data.problem))}`}</p>`});
      for(const t of data.tasks||[])if(hit(matches,name,t))rows[inGroup(t)].push([t,()=>task(name,t,"list",space?"":name)]);
      for(const i of data.items||[])if(!query||matches(["#"+i.id.replace(/^m/,""),i.title,i.note,alsoCalled(i.title,"host",query,search),alsoCalled(i.note,"host")]))(i.kind==="mark"?marks:reports).push([i,()=>item(i,"list")]);
    }
    const ready=spaces.every(name=>lists[name]?.stamp&&!lists[name].problem&&!lists[name].failed),found=[...Object.values(rows),reports,marks].some(g=>g.length);
    for(const [key,name] of groups){
      const group=rows[key];
      if(key==="working"&&crewed)continue;
      if(!space)group.sort(([a],[b])=>(a.group==="paused")-(b.group==="paused")||b.at-a.at);
      if(group.length)parts.push(section(key,space==="host"&&ownGroups[key]||name,group,key==="quiet"?`<p class="ov-by">${tr`${space==="host"?tr`The controller marked these as in progress but has not updated them for 10 minutes`:tr`The board says in progress, but the helpers have logged nothing for 10 minutes`}, and nothing shows who is on it. They may be busy, or they may have stopped.`}</p>`:["done","dropped"].includes(key)?`<p class="ov-by">${tr`Last 7 days`}</p>`:""));
      else if(key==="working"&&!query&&lists[space]?.tasks)parts.push({key:space+"/working",cls:"ov-group",html:`<h2>${tr`In progress`}</h2><p class="ov-none">${tr`No known tasks in progress.`}</p>`});
    }
    if(reports.length)parts.push(section("reports",reports.length<30?tr`Reports of the last 7 days`:tr`Reports from the last 7 days (up to 30)`,reports));
    if(marks.length)parts.push(section("marks",marks.length<30?tr`Marked by the controller`:tr`Controller marks from the last 7 days (up to 30)`,marks));
    if(query&&ready&&!found)parts.push({key:"none",cls:"ov-group",html:`<p class="empty">${tr`Nothing found for “${esc(query)}”. ${space?tr`Only ${esc(titles[space])} was searched. `:""}Tasks finished earlier are not here. The search in the sidebar can find them.`}</p>`});
    return parts;
  }
  function draw(){
    const parts=!summary?[{key:"wait",cls:"ov-group",html:`<p class="empty">${esc(failed||tr`Loading…`)}</p>`}]:
      space||query?drawList():summary.spaces.map(s=>({key:"card/"+s.space,cls:"ov-card"+(s.space==="host"?" host":""),space:s.space,path:"tasks/"+s.space,html:card(s)}));
    if(failed&&summary)parts.unshift({key:"failed",cls:"ov-group",html:`<p class="gold">${tr`No connection right now. This is how things stood ${ago(summary.at)}.`}</p>`});
    body.classList.toggle("cards",!space&&!query);
    patch(body,parts);
  }
  const current=page={root,draw,wanted:()=>space?[space]:query?[...boards(),"host"]:[]};
  let searching=false;
  find.oninput=async()=>{
    query=find.value.trim();search={};draw();
    // One read covers all keystrokes until it answers. Draw uses the latest query.
    if(searching)return;
    const missing=current.wanted().filter(s=>!lists[s]?.stamp);
    if(!missing.length)return;
    searching=true;
    try{await Promise.all(missing.map(list));}
    finally{searching=false;}
    if(root.isConnected)draw();
  };
  root.addEventListener("click",e=>{
    // Marking text on a card is not a tap on it.
    if(String(getSelection())&&!e.target.closest("button,a"))return;
    const card=e.target.closest("[data-path]"),rest=e.target.closest("[data-open],[data-older]"),jump=e.target.closest("[data-jump]");
    if(card&&!e.target.closest("button,a"))open(card.dataset.path);
    if(rest){const id=rest.dataset.open||"older/"+rest.dataset.older;opened.has(id)?opened.delete(id):opened.add(id);draw();}
    if(jump)body.querySelector(`[data-group="${jump.dataset.jump}"]`)?.scrollIntoView({block:"start"});
  });
  draw();
  // The page is in the document by the time this answers.
  refresh();
  return root;
}
