// Tasks: where every project stands. One card per workspace, and its task list one tap further. Read-only.
import {serverNow} from "./clock.js";
import {many,say,starter,tr} from "./lang.js";
import {searchFor,api,age,esc,hours,scrollStrip,when} from "./ui.js";
import {decisionCounts} from "./attention.js";
import {face} from "./faces.js";
import {reportLinks} from "./places.js";
import {sayThis} from "./floating.js";
import * as asked from "./asked.js";
import * as sessions from "./rules.js";
import {providers,targets} from "./targets.js";
import * as translation from "./shown.js";
const {alsoCalled,inChinese,toRead,nobody,other=()=>""}=translation;

const titles=Object.fromEntries(targets.filter(t=>t.kind==="controller").map(t=>[t.id,t.title]));
const short=Object.fromEntries(targets.filter(t=>t.short).map(t=>[t.id,t.short]));
document.addEventListener("joined",({detail:t})=>{if(t.kind==="controller")titles[t.id]=t.title;});
const PERIOD=4000,OLD=600,FEW=10;
// Is it moving? The word for each task comes from hub/moving.py.
const lanes=[["now",tr`In progress`],["yours",tr`Waiting for you`],["next",tr`Next`],["parked",tr`Parked`],["done",tr`Finished`]];
const midnight=()=>new Date(serverNow()).setHours(0,0,0,0)/1000;
const live={active:tr`Controller busy`,idle:tr`Controller idle`,offline:tr`Controller offline`};
const makers=Object.fromEntries(providers.flatMap(p=>[[p.maker,p.name],[p.id,p.name]]));

const lists={},opened=new Set(),drawn=new WeakMap();
let summary=null,failed="",query="",page=null,aim="",open=()=>{},staff=null;
// Expire the count with the controller sample. OLD applies to individual signs of work.
const fresh=()=>!!summary&&seconds()-summary.at>=-30&&seconds()-summary.at<10;

const seconds=()=>serverNow()/1000;
const past=at=>{const n=seconds()-at;return n>=-30&&n<60?tr`just now`:age(at);};
// What a moment stands for. The page writes it anew as time passes.
const after={"":x=>x,start:x=>tr`started ${x}`,sign:x=>tr`last active ${x}`,moved:x=>tr`moved on ${x}`,done:x=>tr`finished ${x}`,begin:x=>tr`started ${x}`,end:x=>tr`ended ${x}`,
  still:x=>tr`nobody on it for ${duration(x)}`,since:x=>tr`put aside ${x}`,said:x=>tr`said this ${x}`};
const ago=(at,kind="")=>`<time data-ago="${esc(at)}" data-after="${kind}" title="${esc(when(at))}"></time>`;
export const agoText=(at,kind)=>esc(after[kind](past(at)));  // For the page of one task, which draws itself again.
const go=(path,html,cls="",key="")=>`<button type="button" class="${cls}" data-go="${esc(path)}"${key?` data-key="${esc(key)}"`:""}>${html}</button>`;
const boards=()=>(summary?.spaces||[]).filter(s=>s.space!=="host").map(s=>s.space);
export function who(owner=""){
  if(owner==="host")return tr`The controller itself`;
  const [maker,role]=owner.split(":");
  return owner?[makers[maker]||maker,role].filter(Boolean).join(" · "):tr`not assigned yet`;
}
// Who works right now, with which model and which effort. The controllers choose it, the page only shows it.
export const efforts={none:"Off",minimal:"Minimal",low:"Low",medium:"Medium",high:"High",xhigh:"Very high",max:"Max",ultra:"Ultra",persistent:"Persistent"},CREW=6;
// A number of tasks says so, as a number of people does, so that nobody adds one to the other.
const units={now:n=>tr`${n} ${many(n,"task","tasks")} in work`,yours:n=>tr`${n} ${many(n,"waits","wait")} for you`,next:n=>tr`${n} ${many(n,"task","tasks")} next`,parked:n=>tr`${n} ${many(n,"task","tasks")} parked`,done:n=>tr`${n} ${many(n,"task","tasks")} done today`};
const headcount=n=>n==="?"?tr`People unknown`:n?tr`${n} ${many(n,"person","people")} at work`:tr`Nobody is working`;
// How long a whole session has worked and how often its context was compacted, not only what it does now. The limit is that of hub/health.py.
const lasted=w=>{
  if(w?.worked==null&&w?.compactions==null)return tr`Total work and compactions unknown`;
  const time=w.worked==null?"":hours(w.worked),n=w.compactions;
  return [!time?tr`Total work unknown`:w.least?tr`At least ${time} of work in total`:tr`${time} of work in total`,n==null?tr`compactions unknown`:w.least?tr`compacted at least ${n} ${many(n,"time","times")}`:tr`compacted ${n} ${many(n,"time","times")}`].join(" · ");
};
const wornText=w=>`<span class="ov-worn"${w?.due?" data-due":""}>${esc(lasted(w))}</span>`;
// A chat hands over by itself. For everyone else its controller does. Both begin with a sentence in the draft, and only the owner sends it.
export const relieve=({space,chat,name,task})=>chat?sayThis(chat,
  tr`Long session. Update the brief with unfinished, active, paused and protected work. Tell me when ready. Wait for me to confirm the switch.`,tr`Plan a handover`):
  sayThis(space,tr`Let “${name||tr`this helper`}” hand over, and start a new one that goes on with ${task||tr`what it has in hand`}. First it writes a brief: what is done, what is not, what must not be touched. The new one goes on from that brief, and nothing gets lost.`,tr`Ask for a new one`);
const model=r=>r.model?(r.usual?.includes("model")?tr`Default`+" ":"")+r.model:tr`model not reported`;
const effort=(r,word=tr`Effort:`+" ")=>`<i class="ov-effort" data-level="${esc(r.effort||"")}"${r.usual?.includes("effort")?` title="${r.ai==="codex"?tr`Not stated at the start. This is the default of Codex on this computer`:tr`Not stated at the start. It works at the same level as its controller`}"`:""}>${word}${efforts[r.effort]||tr`not stated`}</i>`;
const pacificTime=new Intl.DateTimeFormat("en-US",{timeZone:"America/Los_Angeles",hourCycle:"h23",hour:"2-digit",minute:"2-digit"});
export function codexWindow(until){
  if(!Number.isFinite(until)||until<=seconds()||until>8.64e12)return "";
  return tr`Codex helpers uncapped until ${pacificTime.format(until*1000)} Los Angeles time`;
}
// Who works, who waits, who is done and how many places are free. hub/people.py counts them once, and every place on the page shows
// these numbers: the cards, the list of a workspace, the left list, the button and the window for setting the agents.
function team({working,controller,chats,helpers}){
  if(working===1&&controller)return tr`only the controller`;
  const all=[controller&&tr`Controller`,chats&&tr`${chats} ${many(chats,"chat","chats")}`,helpers&&tr`${helpers} ${many(helpers,"helper","helpers")}`].filter(Boolean),last=all.pop();
  return all.length?tr`${all.join(tr`, `)} and ${last}`:last||"";
}
// The chats that a project runs itself stand at the left whatever number is set. So the number of its agents begins with them.
export const chatStates={busy:tr`Busy`,idle:tr`Idle`,offline:tr`Offline`,unknown:tr`Status unknown`};
export const whole=(open,more)=>tr`${open+more} agents in all: ${open} open at the left + ${more} more`;
// Helpers beyond the number that was set. They finish their work first.
export const finishing=(accounts,limit)=>Object.entries(accounts||{}).reduce((n,[key,a])=>n+Math.max(0,a.working-limit(key,a)),0);
export const finishingText=n=>n?tr`${n} ${many(n,"helper still finishes","helpers still finish")} the work`:"";
function roster(s,names=false){
  const chats=s.fixed||[],p=s.people||{};
  if(!chats.length)return "";
  const planned=p.limit!=null&&!codexWindow(s.staffing?.codexOpenUntil),more=planned&&finishingText(finishing(p.accounts,(key,a)=>a.limit||0));
  return `<p class="ov-roster">${planned?whole(chats.length,p.limit):tr`${chats.length} ${many(chats.length,"agent","agents")} open at the left`}${more?" · "+more:""}</p>${names?`<p class="ov-rest ov-fixed">${
    chats.map(c=>`<span data-state="${esc(c.state)}">${toRead(c.name,s.space)} ${chatStates[c.state]}</span>`).join("")}</p>`:""}`;
}
const left=p=>[p.done&&tr`${p.done} ${many(p.done,"result","results")} not taken yet`,p.failed&&tr`${p.failed} failed`].filter(Boolean);
const missed=(c,p)=>!!(c?.partial||c?.other||c?.omitted||c?.unknown||c?.told||p?.unsure||p?.partial);
export function tiles({people:p,crew,staffing}){
  if(!p)return "";
  const open=p.free==null||codexWindow(staffing?.codexOpenUntil);
  const tile=(kind,number,name,note)=>`<span data-kind="${kind}"${+number?"":" data-none"}><b>${number}</b><i>${name}</i><small>${note}</small></span>`;
  return `<div class="ov-tiles">${tile("working",!p.working&&missed(crew,p)?"?":p.working,tr`people at work`,team(p)||(p.working?"":missed(crew,p)?tr`reading incomplete`:tr`nobody right now`))}${
    tile("waiting",p.waiting,tr`people waiting`,p.waiting?tr`hold a place, not started`:tr`nobody waits`)}${
    tile("done",p.finished??p.done+p.failed,tr`people finished`,[p.finished!=null&&tr`in 24 hours`,...left(p)].filter(Boolean).join(tr`, `))}${
    tile("free",open?tr`Any`:p.free,tr`Free`,open?tr`no limit set`:tr`of ${p.limit}`)}</div>${p.idle&&!p.working&&!missed(crew,p)?`<p class="ov-tally">${esc(idleLine(p))}</p>`:""}`;
}
function idleLine(p){
  const idle=p.idle;
  if(!idle)return tr`Nobody is working`;
  const how={owner:tr`Waits for you`,quota:tr`Waiting for quota to reset`,finished:tr`Everything is done`,not_started:tr`Nobody has begun the next one`,
    quiet:tr`Nobody has begun the next one`,paused:tr`The rest is parked`,blocked:tr`Something else comes first`,review:tr`Nobody has begun the next one`};
  return [idle.since?tr`Nobody working since ${when(idle.since)}`:tr`Nobody is working`,how[idle.reason]].filter(Boolean).join(" · ");
}
// What the four numbers leave out.
function rest({crew:c,people:p,staffing:plan}){
  // A worker may have several rows. Count people by worker key and board records by task ID.
  const active=new Set(),linked=new Set(),board=new Set();
  for(const r of c.rows||[]){
    if(r.told&&r.task)board.add(r.task);
    if(r.controller||r.idle||r.unknown||r.told)continue;
    active.add(r.key);
    if(r.task)linked.add(r.key);
  }
  const unlinked=active.size-linked.size;
  return [codexWindow(plan?.codexOpenUntil),p?.unsure&&tr`${p.unsure} may or may not still work`,c.partial&&tr`The worker list is incomplete`,
    c.other&&tr`${c.other} other active Codex ${many(c.other,"turn has","turns have")} no worker match`,c.omitted&&tr`${c.omitted} more ${many(c.omitted,"agent","agents")} omitted`,
    ...Object.entries(c.ais||{}).map(([k,n])=>(makers[k]||tr`Other`)+" "+n),
    unlinked&&tr`${unlinked} of them without a linked task`,board.size&&tr`${board.size} ${many(board.size,"task","tasks")} seen only on the board`,c.idle&&tr`${c.idle} open but idle`].filter(Boolean);
}
// The same numbers in one sentence.
function tally(s){
  const p=s.people||{},who=team(p);
  return [p.working?tr`${p.working} at work`+(who&&tr` (${who})`):!missed(s.crew,p)&&idleLine(p),
    p.waiting&&tr`${p.waiting} waiting`,p.finished&&tr`${p.finished} finished in 24 hours`,...left(p),
    p.free!=null&&!codexWindow(s.staffing?.codexOpenUntil)&&tr`${p.free} of ${p.limit} places free`,...rest(s)].filter(Boolean).join(" · ");
}
// The agents at work in one workspace, the controller first: one entry for each, however many tasks it has. The number is the length of
// this list, see count() in hub/people.py, so behind a number stand exactly that many names.
const resting=r=>!!(r.idle||r.unknown||r.told);
function atWork(s){
  const found=new Map();
  for(const r of s?.crew?.rows||[]){
    if(resting(r))continue;
    found.get(r.key)?.tasks.push(r)||found.set(r.key,{...r,tasks:[r]});
  }
  return [...found.values()].sort((a,b)=>!!b.controller-!!a.controller);
}
const unsure=c=>(c?.unknown||0)+(c?.other||0);
const uncounted=n=>n?`<p class="ov-rest">${tr`${n} more with unknown activity, not counted`}</p>`:"";
const nameOf=(r,seat,item)=>r.controller?tr`Controller`:r.helper||r.chat?r.name?toRead(r.name,r.seat||seat,{item}):tr`Unnamed agent`:esc(r.name?who(r.name):makers[r.ai]||tr`Unnamed agent`);
const titleOf=(r,seat,item)=>r.about||r.title?(r.review?tr`Review: `:"")+toRead(r.about||r.title,seat,{item}):"";
function observedHelpers(space){
  const s=fresh()&&summary.spaces.find(s=>s.space===space);
  return s?.people?{at:summary.at,partial:missed(s.crew,s.people),accounts:s.people.accounts,html:tiles(s)}:null;
}
// How many helpers a project may have, and with which model and effort everyone there works, which an optional module asks for.
const staffButton=space=>staff&&Object.hasOwn(titles,space)?`<button type="button" class="soft ov-staff" data-staff="${esc(space)}">${tr`Set agents`}</button>`:"";
function staffWindow(button){
  const project=button.dataset.staff;
  staff(project,titles[project],{observed:()=>observedHelpers(project),changed:refresh},button);
}
// The line that counts the workers has the way to their settings beside it.
const beside=(space,line)=>staffButton(space)?`<div class="crew-line">${line}${staffButton(space)}</div>`:line;
// One line in the left list when nobody works there or nobody can tell. Those at work have a list of their own, see helpersBox().
export function crewLine(space,icon){
  const s=fresh()?summary.spaces.find(s=>s.space===space):null;
  if(!s?.people||s.people.working||help(space)?.running)return "";
  return beside(space,`<button type="button" class="side-action" data-crew data-go="tasks/${esc(space)}" title="${esc(tally(s))}">${icon("list")}${headcount(missed(s.crew,s.people)?"?":0)}</button>`);
}
// Who a controller has opened in its own session. On its card, and below it in the left list. The number counts those at work, as everywhere.
const HELPERS=document.documentElement.dataset.hub+"-helpers",folds=new Set((()=>{try{return JSON.parse(localStorage.getItem(HELPERS))||[];}catch{return [];}})());
const help=seat=>fresh()?summary.helpers?.[seat]:null;
const helpHead=h=>h.running?[tr`Helpers of this chat`,""]:[tr`Agents that helped in the last 24 hours`,h.total];
const helpState=r=>{
  if(r.ended)return ["done",tr`Ended`];
  // Match crew.helping: the start is the first signal, until one more is seen.
  const stamp=r.sign??r.since,age=summary.at-stamp;
  if(stamp!=null&&(age< -30||age>=OLD))return ["quiet",r.sign?tr`Quiet`:tr`Activity unknown`];
  return ["working",r.sign?tr`Busy`:tr`Started`];
};
const spaceOf=seat=>targets.find(t=>t.id===seat)?.parent||seat;
// First what the helper works on, then who it is. One with several tasks opens the list.
function helper(seat,r,time,item){
  const [state,word]=helpState(r),[first,...others]=r.tasks,name=r.title?toRead(r.title,seat,{item}):tr`Unnamed agent`,space=spaceOf(seat);
  const facts=[first&&name,time(r.since,"begin"),r.ended?time(r.ended,"end"):r.sign?time(r.sign,"sign"):tr`no recorded activity`,!r.ended&&esc(model(r)),!r.ended&&effort(r)].filter(Boolean);
  const html=`<span class="ov-what"><b>${first?toRead(first.title,seat,{item})+(others.length?tr`, ${others.length+1} tasks in all`:""):name}</b><small>${facts.map(f=>`<span>${f}</span>`).join("")}</small></span><i class="ov-state" data-state="${state}">${word}</i>`;
  if(others.length)return `<div class="ov-helper">${html}</div><div class="ov-assignments">${r.tasks.map(t=>go(`task/${space}/${t.id}`,esc(t.id),"soft")).join("")}</div>`;
  return first?go(`task/${space}/${first.id}`,html,"ov-helper"):`<div class="ov-helper">${html}</div>`;
}
const omitted=n=>n>0?`<p class="ov-rest">${tr`${n} more ${many(n,"agent","agents")} omitted`}</p>`:"";
const activeHelpers=h=>h.rows.filter(r=>!r.ended).sort((a,b)=>(helpState(a)[0]==="working")-(helpState(b)[0]==="working"));
function helperRows(seat,h,time,all,item){
  const old=h.rows.filter(r=>r.ended),now=activeHelpers(h);
  return (now.map(r=>helper(seat,r,time,item)).join("")+(now.length&&old.length?`<button type="button" class="ov-older" data-older="${esc(seat)}" aria-expanded="${all}">${all?tr`Show less`:tr`${old.length} that ended earlier`}</button>`:"")+(all||!now.length?old.map(r=>helper(seat,r,time,item)).join(""):""))+omitted(h.total-h.rows.length)+'<p class="ov-rest">'+tr`These helpers only take instructions from the controller. Contact the controller directly.`+"</p>";
}
// In the left list each one that works is a small card: who, how it goes, and below that its task. The rest is in the tooltip.
// Whoever has gone quiet stands first. The finished ones lie behind one line.
const duration=text=>text.replace(/\u524d$| ago$/,""),span=at=>duration(past(at));
function aide(seat,r){
  const [state,status]=helpState(r),{tasks}=r,name=r.title||tr`Unnamed agent`,fresh=seconds()-r.since<60,space=spaceOf(seat);
  const word=r.ended?past(r.ended):!r.sign?status:state==="working"?fresh?tr`just started`:tr`Busy ${span(r.since)}`:tr`quiet ${span(r.sign)}`;
  const plain=text=>inChinese(text,seat)||text,more=[plain(name)+" · "+status,...tasks.map(t=>plain(t.title)),!r.ended&&[model(r),tr`Effort:`+" "+(efforts[r.effort]||tr`not stated`)].join(" · "),[after.begin(past(r.since)),r.ended?after.end(past(r.ended)):r.sign?after.sign(past(r.sign)):tr`no recorded activity`].join(tr`, `)].filter(Boolean).join("\n");
  const html=`<span class="aide-who"><i class="live" data-live="${state}"></i><b class="fade">${toRead(name,seat)}</b><span class="aide-state">${esc(word)}</span></span>${
    tasks.length?`<small><span class="fade">${toRead(tasks[0].title,seat)}</span>${tasks.length>1?`<span>${tr`${tasks.length} ${many(tasks.length,"task","tasks")}`}</span>`:""}</small>`:""}`;
  const settings=r.ended||!(r.model||r.effort)?"":`<small>${esc(model(r))} · ${efforts[r.effort]||tr`not stated`}</small>`;
  const start=`class="aide" data-state="${state}" title="${esc(more)}"`;
  return tasks.length?`<button type="button" ${start} data-go="${esc(tasks.length>1?"tasks/"+space:`task/${space}/${tasks[0].id}`)}">${html}${settings}</button>`:`<div ${start}>${html}${settings}</div>`;
}
// The compact strip covers the workspace. Each folder below it covers only that chat.
export function helping(space){
  const s=fresh()&&summary.spaces.find(s=>s.space===space);
  return s?.people?s.people.working||(missed(s.crew,s.people)?"?":0):help(space)?.working||0;
}
export const attached=space=>fresh()&&!!(summary.spaces.some(s=>s.space===space&&s.people)||help(space)?.running);
export const showHelpers=seat=>folds.delete(seat);
// Everyone else at work beside the helpers of this chat: its controller, a job, another chat of the project.
function mate(space,r){
  const tasks=r.tasks.filter(t=>t.task),first=tasks[0],text=first?titleOf(first,space):r.about?titleOf(r,space):"",name=nameOf(r,space);
  return `<button type="button" class="aide" data-state="working" data-go="${first&&tasks.length===1?`task/${space}/${first.task}`:"tasks/"+space}"${first&&tasks.length===1?"":" data-crew"}>
    <span class="aide-who"><i class="live" data-live="working"></i><b class="fade">${name}</b><span class="aide-state">${r.since&&!r.controller?tr`Busy ${span(r.since)}`:tr`Busy`}</span></span>${
    text?`<small><span class="fade">${text}</span>${tasks.length>1?`<span>${tr`${tasks.length} ${many(tasks.length,"task","tasks")}`}</span>`:""}</small>`:""}${r.model||r.effort?`<small>${esc(model(r))} · ${efforts[r.effort]||tr`not stated`}</small>`:""}</button>`;
}
// Below a controller stand all who work in its project, below another chat its own helpers. The number is that of the cards.
// Whoever has gone quiet comes after them and is not counted.
export function helpersBox(seat,icon){
  const h=help(seat),s=fresh()?summary.spaces.find(s=>s.space===seat):null;
  const others=atWork(s).filter(r=>!h||!r.helper||(r.seat||seat)!==seat);
  if(!h&&!others.length)return "";
  const now=h?activeHelpers(h):[],busy=now.filter(r=>helpState(r)[0]==="working"),quiet=now.filter(r=>!busy.includes(r)),gone=h?h.total-h.running:0;
  const on=!folds.has(seat),all=opened.has("older/"+seat),n=others.length+busy.length,some=n||now.length;
  const line=(what,name,count,open,cls,title="")=>`<button type="button" class="side-action folder ${cls}" ${what}="${esc(seat)}" aria-expanded="${open}" title="${esc(title)}">${name}<span class="push">${count}</span>${icon(open?"down":"right")}</button>`;
  const note=tr`These helpers only take instructions from the controller. Contact the controller directly.`;
  const ended=gone?line("data-older",some?tr`Ended`:icon("agent")+tr`Agents that helped in the last 24 hours`,gone,all,some?"aide-ended":"ov-helpers",note)+
    (all?`<div class="aides ended" data-aides="older/${esc(seat)}">${h.rows.filter(r=>r.ended).map(r=>aide(seat,r)).join("")}${omitted(gone-h.rows.length+now.length)}</div>`:""):"";
  if(!some)return ended;
  return beside(seat,line("data-helpers",icon("agent")+(s?tr`Working now`:tr`Helpers at work in this chat`),n?tr`${n} ${many(n,"person","people")}`:"?",on,"ov-helpers",s?.people?tally(s):note))+(on?`<div class="aides" data-aides="${esc(seat)}">${others.map(r=>mate(seat,r)).join("")}${busy.map(r=>aide(seat,r)).join("")}${
    quiet.length?`<p class="aide-rest">${tr`${quiet.length} more with unknown activity, not counted`}</p>`+quiet.map(r=>aide(seat,r)).join(""):""}${h?omitted(h.running-now.length):""}</div>${ended}`:"");
}

const total=()=>!fresh()?"–":summary.agents||(summary.spaces.some(s=>missed(s.crew,s.people))?"?":0);
function mark(){
  const count=document.querySelector("#tasksCount"),button=document.querySelector("#tasksButton");
  // The number is the agents at work, the controllers too, the same as below each workspace in the left list. A tap shows who they are.
  const number=total();
  if(count.textContent!==String(number))count.textContent=number;
  const title=fresh()?`${tr`Tasks`} · ${number==="?"?tr`reading incomplete`:tr`${number} ${many(number,"agent","agents")} at work`} · ${tr`${summary.working} ${many(summary.working,"task","tasks")} in progress`}`:(tr`Tasks`+" · "+tr`Data unavailable. Content not updated. Reload later.`);
  if(button.title!==title){button.title=title;button.setAttribute("aria-label",title);}
}

// The task and the live roster arrive independently. Keep only the open task.
let updateThread;
export function taskThread(t,box){
  const s=t.space,item="thread/"+s+"/"+t.id,limit=10;
  const states={open:tr`Waiting for you`,later:tr`Later`,resolved:tr`Resolved`,held:tr`Waiting for delivery to the chat`,chat:tr`Decided`,
    stopped:tr`Stopped by you.`,queued:tr`In the chat, waiting to be picked up`,sent:tr`Handed to the controller, not confirmed yet`,delivered:tr`Delivered`};
  function workers(){
    if(!fresh())return [];
    const rows=summary.spaces.find(a=>a.space===s)?.crew?.rows||[];
    const crew=rows.filter(r=>r.task===t.id&&!r.controller&&!r.told);
    if(crew.length)return crew;
    return Object.entries(summary.helpers||{}).flatMap(([seat,h])=>spaceOf(seat)===s?
      h.rows.filter(r=>r.tasks.some(a=>a.id===t.id)).map(r=>({...r,seat,name:r.title})):[]);
  }
  function line(r){
    const read=text=>toRead(text,r.seat||s,{item});
    let path,title,text;
    if(r.kind==="helper"){
      path="tasks/"+s;
      title=[tr`Helper`,r.matched&&tr`matched by the time it started`,r.ended?tr`Ended`:r.idle?tr`open, idle`:r.unknown&&tr`Activity unknown`].filter(Boolean).join(" · ");
      text=r.name?read(r.name):tr`Unnamed agent`;
    }else if(r.kind==="ask"){
      path=`briefing/decide/${s}/${r.id}`;
      title=tr`Decision`+" · "+states[r.state];
      const answer=[r.choice&&read(r.choice),r.words&&esc(r.words)].filter(Boolean).join(" · ");
      text=read(r.text)+(answer?`<span>${answer}</span>`:"");
    }else if(r.kind==="report"){
      path=`briefing/reports/${s}/${r.id}`;
      title=tr`Reports`;
      text=read(r.text)+(r.summary?`<span>${read(r.summary)}</span>`:"");
    }else{
      path=`briefing/tasks/${s}/${r.id}`;
      title=r.kind==="origin"?tr`Original message`:tr`Message`;
      text=esc(r.text?.startsWith("Assigned task: ")?say(r.text):r.text||tr`(no text)`);
    }
    return go(path,`<small>${title}${r.at?" · "+esc(when(r.at)):""}</small>${text}`,"ov-related");
  }
  let last,all=false;
  function draw(){
    if(!box.isConnected){updateThread=null;return;}
    const crew=workers(),key=JSON.stringify([all,crew]);
    if(key===last)return;
    last=key;
    const rows=[...t.thread||[],...crew.map(r=>({...r,kind:"helper",at:r.ended||r.since||0}))].sort((a,b)=>b.at-a.at);
    // Keep the source and the latest entry of each kind in view, even in a long thread.
    const seen=new Set();
    const preview=rows.filter((r,n)=>{
      const kind=r.kind==="ask"&&["open","later"].includes(r.state)?r.state:r.kind;
      const keep=n<limit||!seen.has(kind);
      seen.add(kind);
      return keep;
    });
    const content=(all?rows:preview).map(line).join("");
    box.innerHTML=rows.length?`<h3>${tr`Related activity`} ${other(item)}</h3>${content}${
      rows.length>preview.length?`<button type="button" class="soft" aria-expanded="${all}">${all?tr`Show less`:tr`Show ${rows.length-preview.length} more`}</button>`:""}`:"";
    const more=box.querySelector("[aria-expanded]");
    if(more)more.onclick=()=>{all=!all;draw();box.querySelector("[aria-expanded]")?.focus();};
  }
  updateThread=draw;
  t.working=workers;  // For the effort that they use, see asked.js.
  draw();
}

let turn=0,received=0;
let sent=0;
const answered={};
async function list(space){
  const old=lists[space],n=++sent;
  let next;
  try{
    next=await api("overview/"+space+(old?.stamp?"/"+old.stamp:""));
    if(next.same)next={...old,at:next.at,failed:""};
  }catch(err){next={...old,space,failed:err.message};}
  // A slow answer must not replace that of a later request.
  if(n<answered[space])return;
  answered[space]=n;lists[space]=next;
}
// The chats that the owner took out of the left list. Its fold there and in the window of the project says how many.
export const removed=space=>summary?.spaces.find(s=>s.space===space)?.removed||[];
const side=()=>JSON.stringify(fresh()?[summary.helpers,summary.spaces.map(s=>s.removed),summary.spaces.map(s=>s.crew&&[s.space,tally(s),s.people?.accounts,atWork(s).map(r=>[r.key,r.name,r.tasks.map(t=>t.task||t.about)])])]:null);
let sided="null";  // What the left list shows.
function redraw(){
  updateThread?.();
  const now=side();
  if(now!==sided){sided=now;document.dispatchEvent(new Event("helpers"));}
  mark();
  if(page?.root.isConnected)page.draw();
}
async function refresh(initial){
  if(document.hidden)return;
  // A poll can take more than PERIOD. Only a newer answer can make this answer too late.
  const n=++turn,base=summary;
  const listPage=page;
  const wanted=listPage&&(listPage.root.isConnected||listPage.root===initial)?listPage.wanted():[];
  const loading=wanted.map(list);
  try{
    // Only the page Tasks shows every task that the owner gave.
    const next=await api("overview","GET",null,{"X-Day-Start":String(midnight()),...listPage?{"X-Given":"1"}:{},...base?.stamp?{"X-Have":base.stamp}:{}});
    if(n<received)return;
    summary=next.same?{...base,at:next.at}:next;
    failed="";
  }catch(err){if(n<received)return;failed=err.message||tr`Could not load new content. Nothing updated. Reload the page.`;}
  received=n;
  redraw();
  if(loading.length){
    // Fast lists were already drawn with the summary. Only redraw for a later result.
    const shown=wanted.map(s=>lists[s]);
    await Promise.all(loading);
    if(n===received&&page===listPage&&page.root.isConnected&&wanted.some((s,i)=>lists[s]!==shown[i]))page.draw();
  }
}
export function startOverview(go,window){
  open=go;staff=window;
  // The page opens after this, and its list of workers comes to the top.
  const lead=()=>{aim="people";setTimeout(()=>{if(page?.root.isConnected)page.draw();},80);};
  document.querySelector("#tasksButton").onclick=()=>{query="";lead();open("tasks");};
  // A hanging request must not leave old totals in the rail or the open page.
  setInterval(()=>{if(!document.hidden&&sided!=="null"&&!fresh())redraw();},1000);
  setInterval(()=>{if(!document.hidden)refresh();},PERIOD);
  document.addEventListener("visibilitychange",refresh);
  document.addEventListener("chats",()=>refresh());
  document.querySelector("#hosted").addEventListener("click",e=>{
    if(e.target.closest("[data-crew]"))lead();
    const edit=e.target.closest("[data-staff]"),box=e.target.closest("[data-helpers],[data-older]");
    if(edit)return staffWindow(edit);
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
  const find=key=>key&&[...body.querySelectorAll("[data-key]")].find(n=>n.dataset.key===key);
  if(held&&!body.contains(document.activeElement))find(held)?.focus({preventScroll:true});
  const same=first&&find(first.dataset.key),moved=same?same.getBoundingClientRect().top-at:0;
  if(Math.abs(moved)>=1)box.scrollTop+=moved;
}

export function tasksPage(wanted,icon){
  const space=Object.hasOwn(titles,wanted)?wanted:"";
  const root=document.createElement("div");
  root.className="workspace ov-page";
  const tabs=["",...Object.keys(titles).filter(s=>s!=="host"),"host"];
  root.innerHTML=`<div class="ov-tools"><div class="ov-filter" role="group" aria-label="${tr`Show only one workspace`}">${tabs.map(s=>
      `<button type="button" data-go="tasks${s&&"/"+s}" data-space="${s||"all"}" aria-pressed="${s===space}">${s?`<span class="full">${esc(titles[s])}</span><span class="short">${esc(short[s]||titles[s])}</span>`:tr`Overview`}</button>`).join("")}</div>
    <button type="button" class="soft ov-sessions" data-go="tasks/sessions">${tr`Sessions`}</button>
    <label class="ov-find">${icon("search")}<input type="search" placeholder="${tr`Task, ID or person`}" aria-label="${tr`Task, ID or person`}" autocomplete="off"></label></div>
    <div class="ov-body"></div>`;
  const body=root.querySelector(".ov-body"),find=root.querySelector("input"),way=root.querySelector(".ov-sessions");
  find.value=query;
  let search={};  // Keep this search independent of the sidebar.
  scrollStrip(root.querySelector(".ov-filter"));

  // One button for the whole page switches its text. Each field keeps its original translation destination, also a question from a child chat.
  const listItem="overview/list/"+(space||"all");
  const read=(text,s,about=s)=>toRead(text,about,{item:listItem});
  const tagOf=s=>`<span class="ov-tag" data-space="${s}">${esc(short[s]||titles[s]||s)}</span>`;

  // A row: a picture, what it is, and in small words who does it and how far it is.
  const row=(path,key,picture,title,facts,quote="",calm=false)=>go(path,`${picture}<span class="ov-what"><b>${title}</b><small>${
    facts.filter(Boolean).map(f=>`<span>${f}</span>`).join("")}</small>${quote&&`<small class="ov-note${calm?" calm":""}">${quote}</small>`}</span>`,"ov-task",key);
  const ownerOf=(s,t)=>/ /.test(t.owner)?read(t.owner,s):esc(who(t.owner));
  function task(s,t,part,tag=""){
    const words=text=>read(text,s),closed=asked.ended(t);
    // Work in progress with nobody there must not look like somebody works.
    const all=t.lane==="now"&&!t.runs?.moves&&t.why!=="likely"&&fresh()&&summary.spaces.find(x=>x.space===s);
    const alone=all&&all.crew&&!all.crew.partial&&!atWork(all).some(r=>r.tasks.some(one=>one.task===t.id));
    const facts=[tag&&tagOf(tag),alone&&`<b class="ov-alone">${tr`Nobody seen at it now`}</b>`,t.lane==="now"?!alone&&!t.runs?.moves&&!(t.why==="likely"&&t.owner==="host")&&ownerOf(s,t):t.owner&&t.owner!=="host"&&ownerOf(s,t),part==="search"&&t.title&&esc(t.id),...asked.facts(t,words,ago)];
    const quote=t.ask?tr`Needs your decision: ${read(t.note||"",s,t.asker||s)}`:closed&&asked.outcome(t.said,words);
    const html=row(`task/${s}/${t.id}`,`${part}/${s}/${t.id}`,face(t.owner,`task/${s}/${t.id}`),t.title?read(t.title,s):esc(t.id)+'<i class="ov-hidden">'+tr`Title hidden. Possible file path`+"</i>",
      facts,quote||"",closed);
    const line=t.ask?`<div class="ov-line">${html}${go(`briefing/decide/${s}/${t.ask}`,tr`Decide`,"ov-decide")}</div>`:html;
    const wonder=t.lane==="parked"&&t.why==="held"&&!t.note?`<div class="as-ways">${sayThis(s,tr`Task “${t.id} · ${t.title}”: why is it put aside?`,tr`Ask the controller why`)}</div>`:"";
    return line+wonder+(t.links?.length?`<div class="as-ways">${reportLinks({id:t.id,links:t.links,base:`/tasks/${s}/${t.id}`},s,listItem)}</div>`:"");
  }
  // The dot matches the worker tally. A board event alone cannot confirm a worker.
  function hand(s,r,part){
    const state=r.told?"board":r.idle||r.unknown?"quiet":"working";
    const name=nameOf(r,s,listItem);
    const title=r.task?`${r.review?tr`Review: `:""}${r.about||r.title?read(r.about||r.title,s):`<i class="ov-hidden">${tr`Title hidden. Possible file path`}</i>`}`:
      r.several?tr`Has ${r.several} tasks, unclear which one is in progress`:r.about?read(r.about,s):name||tr`Unnamed agent`;
    const facts=[r.task&&`<b>${esc(r.task)}</b>`,r.tasks?.length>1&&tr`${r.tasks.length} ${many(r.tasks.length,"task","tasks")}`,(r.task||r.several||r.about)&&name,esc(model(r)),r.since&&ago(r.since,"start"),
      r.told&&tr`known only from the task board`,r.matched&&tr`matched by the time it started`,r.idle?tr`open, idle`:r.unknown&&tr`Activity unknown`,
      (r.idle||r.unknown||seconds()-r.sign>=OLD)&&r.sign&&ago(r.sign,"sign"),
      !r.task&&!r.several&&(r.chat?tr`Chat without a linked task`:tr`No linked task`),!r.told&&wornText(r.worn)].filter(Boolean);
    const key=[part,s,r.task,r.key].filter(Boolean).join("/"),html=`<span class="ov-face" data-state="${state}">${face(r.name?.includes(":")?r.name:makers[r.ai]||"",r.task?`task/${s}/${r.task}`:key)}</span>
      <span class="ov-what"><b>${title}</b><small>${facts.map(f=>`<span>${f}</span>`).join("")}</small></span>${effort(r)}`;
    const line=r.task?go(`task/${s}/${r.task}`,html,"ov-task",key):`<div class="ov-task" data-key="${esc(key)}">${html}</div>`;
    return r.worn?.due?`<div class="ov-tired">${line}<div class="as-ways">${relief(s,r)}</div></div>`:line;  // One cell, so that the button stays below its person.
  }
  // One tap to whatever can replace it. A chat that its project runs has the whole handover on its own page.
  function relief(s,r){
    const seat=r.seat||s;
    return r.chat&&!r.controller&&targets.find(t=>t.id===seat)?.ai?go("chat/"+seat,tr`Go to the handover`,"soft"):
      relieve({space:seat,chat:r.controller?s:r.chat&&seat,name:r.name,task:r.task});
  }
  function crew(s,few){
    if(!fresh())return `<p class="ov-tally">${tr`Worker activity is out of date. Current state unknown. Reload the page.`}</p>`;
    // Those who work stand on top of the page.
    const rows=(s.crew.rows||[]).filter(resting),id="crew/"+s.space;
    const all=rows.length<=few+1||opened.has(id);
    return `${tiles(s)}<p class="ov-tally">${esc(rest(s).join(" · "))}</p><div class="ov-crew">${rows.slice(0,all?Infinity:few).map(r=>hand(s.space,r,"crew")).join("")}</div>${
      rows.length>few+1?`<button type="button" class="ov-more" data-open="${id}" aria-expanded="${all}">${all?tr`Show only the first ${few} rows`:tr`Show ${rows.length-few} more ${many(rows.length-few,"row","rows")}`}</button>`:""}`;
  }
  // Behind the number beside Tasks: one line with a name for each it counts.
  function everyone(){
    const n=total(),rows=fresh()?summary.spaces.flatMap(s=>atWork(s).map(r=>[s.space,r])):[];
    const line=([s,r])=>{
      const tasks=r.tasks.filter(t=>t.task),one=tasks.length===1,text=titleOf(tasks[0]||r,s,listItem);
      return `<button type="button" class="ov-one" data-key="${esc(`all/${s}/${r.key}`)}" data-go="${one?`task/${s}/${tasks[0].task}`:"tasks/"+s}"${one?"":" data-crew"}><b class="fade">${nameOf(r,s,listItem)}</b><span class="fade">${
        text}${tasks.length>1?" · "+tr`${tasks.length} ${many(tasks.length,"task","tasks")}`:""}</span>${tagOf(s)}${wornText(r.worn)}</button>`;
    };
    return `<h2 data-group="people">${n==="–"?tr`Who works`:headcount(n)}</h2>${n==="–"?`<p class="ov-rest">${tr`Worker activity is out of date. Current state unknown. Reload the page.`}</p>`:
      `<div class="ov-ones">${rows.map(line).join("")}</div>${uncounted(summary.spaces.reduce((n,s)=>n+unsure(s.crew),0))||(n==="?"?`<p class="ov-rest">${tr`The worker list is incomplete`}</p>`:"")}`}`;
  }
  const item=(i,part)=>i.kind==="mark"?
    row("briefing/tasks/host/"+i.id.slice(1),part+"/"+i.id,`<span class="portrait">${icon("check")}</span>`,read(i.title,"host"),[tr`Marked by the controller`,tr`you ${ago(i.at,"said")}`],i.note?tr`As the controller understood it: ${read(i.note,"host")}`:""):
    `<div class="ov-report">${row(i.link||"briefing/reports/host/"+i.id,part+"/"+i.id,`<span class="portrait">${icon("page")}</span>`,read(i.title,"host"),[tr`Reports`,ago(i.at)])}${reportLinks(i,"host",listItem)}</div>`;
  function helpers(s){
    const h=help(s),id="help/"+s;
    if(!h)return "";
    const [name,count]=helpHead(h),on=opened.has(id);
    return `<div class="ov-help"><button type="button" class="ov-fold" data-open="${id}" data-key="${id}" aria-expanded="${on}">${icon(on?"down":"right")}${name}<b>${count}</b></button>${on?helperRows(s,h,ago,opened.has("older/"+s),listItem):""}</div>`;
  }
  const alive=s=>{const state=sessions.controllerStatus(s.space).state,lead=s.crew?.lead;return `<span class="ov-live" data-state="${esc(state)}">${live[state]||tr`Controller status unknown`}</span>${lead?`<span class="ov-lead">${esc(lead.model||makers[lead.ai])} ${effort(lead)}</span>`:""}`;};
  // What its controller said last about the present.
  function note(s){
    if(!s.now)return "";
    return `<p class="ov-now">${read(starter(s.now.text)||starter(s.now.next),s.space)}</p>${s.now.text&&s.now.next?`<p class="ov-next"><b>${tr`Next`}</b>${read(starter(s.now.next),s.space)}</p>`:""}
      <p class="ov-by">${tr`Update from the controller`} · ${ago(s.now.at)}</p>`;
  }
  // Sidebar chats can be attached without doing any work. These counts stay out of the worker totals.
  function chats(space){
    const listed=targets.filter(t=>t.kind==="agent"&&t.parent===space);
    if(!listed.length)return "";
    const labels={busy:tr`Busy`,idle:tr`Idle`,offline:tr`Disconnected`,unknown:tr`Status unknown`};
    const count={busy:0,idle:0,offline:0,unknown:0};
    for(const agent of listed){
      const state=sessions.linkFor?.(agent.id)?.link||sessions.controllerStatus(agent.id).state;
      count[state==="active"?"busy":Object.hasOwn(count,state)?state:"unknown"]++;
    }
    const status=Object.entries(count).filter(([,n])=>n).map(([key,n])=>labels[key]+" "+n);
    return `<p class="ov-by ov-chats">${[tr`Sidebar chats ${listed.length}`,...status].join(" · ")}</p>`;
  }

  // ---- one project: how many tasks are moving, and why when none is
  // What waits for the owner is counted in questions, so the number is what the tap shows.
  const calls=s=>(s.waiting??s.questions??0)+Object.entries(decisionCounts()).reduce((n,[id,count])=>n+(spaceOf(id)===s.space?count:0),0);
  // The people of a project before its tasks. Added up over the cards they are the number beside Tasks.
  function staffLine(s){
    if(!fresh())return "";
    const n=helping(s.space),who=n&&n!=="?"?team(s.people||{}):"";
    return `<button type="button" class="ov-people" data-crew data-key="staff/${s.space}" data-go="tasks/${s.space}"${n&&n!=="?"?"":" data-none"}><b>${headcount(n)}</b>${who?`<small>${esc(who)}</small>`:""}</button>`;
  }
  function counts(s){
    const found={...s.given?.lanes,yours:calls(s)};
    if(!Object.values(found).some(Boolean))return "";
    return `<div class="ov-lanes">${lanes.map(([key])=>{
      const n=found[key]||0,text=units[key](n).replace(/\d+ ?/,`<b>${n}</b>`),start=`data-lane="${key}" data-key="lane/${s.space}/${key}"`;
      return n?`<button type="button" ${start} data-go="${key==="yours"?"briefing/decide/"+s.space:"tasks/"+s.space}">${text}</button>`:`<span ${start}>${text}</span>`;}).join("")}</div>`;
  }
  function still(s){
    const n=s.given?.lanes||{},p=s.people||{},id=s.space;
    if(s.problem)return esc(say(s.problem));
    if(n.now)return "";
    if(s.going?.nobody)return nobody(s.going.nobody,id);
    if(p.working)return p.working===1&&p.controller?tr`The controller is busy, without naming a task`:tr`${p.working} ${many(p.working,"agent is","agents are")} at work, without naming a task`;
    const why=calls(s)?tr`Waits for you`:p.idle?.reason==="quota"?tr`Waiting for quota to reset`:n.next?tr`Nobody has begun the next one`:n.parked?tr`The rest is parked`:n.done?tr`Everything is done`:tr`No tasks`;
    if(!n.next&&!n.parked&&!n.done&&!calls(s))return s.given?.board?tr`No task from you. Its own board has ${s.given.board} open`:why;
    return !p.idle?.since?why:tr`Nobody working since ${when(p.idle.since)}`+" · "+why;
  }
  const quiet=s=>{const text=still(s);return text&&`<p class="ov-still">${text}</p>`;};
  // Messages that the controller had the chance to arrange and did not, see unheard() in hub/asked.py.
  const forgotten=s=>(s.given?.unsorted||[]).slice(-3).reverse().map(m=>asked.forgotten(m,s.space)).join("");
  function card(s){
    const rows=s.given?.tasks||[],more=(s.given?.lanes.now||0)-rows.length;
    return `<div class="ov-head"><h2>${esc(titles[s.space]||s.space)}</h2><span class="ov-ways">${staffButton(s.space)}${go("tasks/"+s.space,tr`All tasks →`,"ov-open")}</span></div>${roster(s)}${staffLine(s)}${quiet(s)}${forgotten(s)}${counts(s)}${
      rows.length?`<div class="ov-rows">${rows.map(t=>task(s.space,t,"now")).join("")}</div>`:""}${more>0?`<p class="ov-rest">${tr`${more} more in progress`}</p>`:""}`;
  }
  // The owner's switch of hub/going.py.
  const going=({space:id,going:g})=>g?`<div class="ov-going"><button type="button" class="lk-switch" role="switch" aria-checked="${g.on}" data-going="${esc(id)}" data-key="going/${esc(id)}"><i aria-hidden="true"></i><span>${tr`Keep going by itself`}</span></button></div>`:"";
  const head=s=>`<div class="ov-head"><h2>${esc(titles[s.space]||s.space)}</h2>${staffButton(s.space)}${alive(s)}</div>${roster(s,true)}`;
  // Why places are free, from what the Hub knows and what the controller said. Never a guess.
  function room(s){
    const p=s.people||{},plan=s.staffing;
    if(!fresh()||p.free==null||codexWindow(plan?.codexOpenUntil)||!p.limit)return "";
    if(!p.free)return tr`All ${p.limit} places are taken.`;
    const count=(...why)=>(lists[s.space]?.tasks||[]).filter(t=>why.includes(t.why)&&!t.board).length,check=count("check"),after=count("after"),yours=calls(s);
    return [s.fixed?tr`${p.free} of the ${p.limit} extra places free.`:tr`${p.free} of ${p.limit} places free.`,check&&tr`${check} ${many(check,"task waits","tasks wait")} for a check.`,after&&tr`${after} ${many(after,"task waits","tasks wait")} for something else first.`,yours&&tr`${yours} ${many(yours,"waits","wait")} for your decision.`,p.idle?.reason==="quota"&&tr`The quota is used up and has to come back first.`,
      plan?.why?tr`The controller says: ${read(plan.why.text,s.space)}`+` <small>${ago(plan.why.at)}</small>`:tr`The controller has not said why.`].filter(Boolean).join(" ");
  }
  // A controller that rests is not counted, and its session is as old as before.
  const atRest=(s,rows)=>!s.crew?.worn||rows.some(r=>r.controller)?"":`<p class="ov-rest">${tr`The controller rests`} · ${wornText(s.crew.worn)}</p>${
    s.crew.worn.due?`<div class="as-ways">${relief(s.space,{controller:true})}</div>`:""}`;
  // Who works stands first: everyone by name, with the task and since when.
  function people(s){
    if(!fresh())return `<h2 data-group="people">${tr`Who works`}</h2><p class="ov-tally">${tr`Worker activity is out of date. Current state unknown. Reload the page.`}</p>`;
    const why=room(s),rows=atWork(s);
    return `<h2 data-group="people">${headcount(helping(s.space))}</h2>${rows.length?`<div class="ov-crew">${rows.map(r=>hand(s.space,r,"crew")).join("")}</div>`:""}${uncounted(unsure(s.crew))}${atRest(s,rows)}${why&&`<p class="ov-room">${why}</p>`}`;
  }
  // The rest about the helpers, one tap away at the end: numbers, who rests, who has finished, the switch.
  function details(s){
    const id="people/"+s.space,on=opened.has(id);
    return `<h2 data-group="details"><button type="button" class="ov-fold" data-open="${id}" data-key="${id}" aria-expanded="${on}">${icon(on?"down":"right")}${tr`More about the people`}</button></h2>${
      on?`<div class="ov-acts">${going(s)}</div>${crew(s,CREW)}${chats(s.space)}${note(s)}${helpers(s.space)}`:""}`;
  }

  // ---- the list, in groups
  const hit=(matches,s,t)=>!query||matches([t.id,Number.isInteger(t.ask)?"#"+t.ask:"",t.title,t.owner,who(t.owner),lanes.find(([k])=>k===t.lane)[1],titles[s],t.note,alsoCalled(t.title,s,query,search),alsoCalled(t.note,t.asker||s)]);
  function section(key,name,rows,{folded=false,few=FEW,more=""}={}){
    const id=(space||"all")+"/"+key,all=opened.has(id),fold="fold/"+id,expanded=!folded||query||opened.has(fold),title=`${name}<i>${tr`${rows.length} ${many(rows.length,"task","tasks")}`}</i>`;
    const button=folded&&!query?`<button type="button" class="ov-fold" data-open="${fold}" data-key="${fold}" aria-expanded="${expanded}">${icon(expanded?"down":"right")}${title}</button>`:title;
    return {key:id,cls:"ov-group"+(expanded?"":" folded"),html:`<h2 data-group="${key}">${button}</h2>${expanded?`<div class="ov-rows">${(all?rows:rows.slice(0,few)).map(([,render])=>render()).join("")}</div>${more}${
      rows.length>few?`<button type="button" class="ov-more" data-key="more/${id}" data-open="${id}" aria-expanded="${all}">${all?tr`Show only the first ${few}`:tr`Show ${rows.length-few} more`}</button>`:""}`:""}`};
  }
  // First what the owner asked for, the newest message first. A task that has begun comes before one that has not.
  // What a project noted for itself stands apart until somebody is on it. A finished ticket of its own is history at once.
  const groupOf=(t,start)=>t.lane==="done"?t.group==="done"&&t.at>=start&&!t.board?"done":"past":t.board&&!["now","yours"].includes(t.lane)&&!query?"board":t.lane;
  const order=([a],[b])=>!a.why-!b.why||!a.from-!b.from||(b.from||0)-(a.from||0)||a.id.localeCompare(b.id,"en",{numeric:true}),latest=([a],[b])=>b.at-a.at;
  function drawList(){
    const matches=searchFor(query),start=midnight(),spaces=space?[space]:[...boards(),"host"],parts=[],extra=[];
    const rows={now:[],yours:[],next:[],done:[],parked:[],past:[],board:[]},s=space&&!query&&summary?.spaces.find(x=>x.space===space);
    if(s)parts.push({key:space+"/head",cls:"ov-card open",space,html:head(s)},{key:space+"/people",cls:"ov-group",html:people(s)},
      {key:space+"/counts",cls:"ov-card open",space,html:quiet(s)+forgotten(s)+counts(s)});
    for(const name of spaces){
      const data=lists[name];
      if(!data?.stamp){
        parts.push({key:name+"/wait",cls:"ov-group",html:`<p class="empty">${tr`${esc(titles[name]||name)}: ${esc(data?.failed||tr`Loading…`)}`}</p>`});
        continue;
      }
      if(data.failed)parts.push({key:name+"/failed",cls:"ov-group",html:`<p class="gold">${tr`List unavailable. Previous results shown. Reload later.`}</p>`});
      if(data.problem&&!s?.problem)parts.push({key:name+"/problem",cls:"ov-group",html:`<p class="gold">${tr`${esc(titles[name]||name)}: ${esc(say(data.problem))}`}</p>`});
      for(const t of data.tasks||[])if(hit(matches,name,t))rows[groupOf(t,start)].push([t,()=>task(name,t,query?"search":"list",space?"":name)]);
      // Reports have a page of their own. Here they only answer a search.
      if(query)for(const i of data.items||[])if(matches(["#"+i.id.replace(/^m/,""),i.title,i.note,alsoCalled(i.title,"host",query,search),alsoCalled(i.note,"host")]))extra.push([i,()=>item(i,"list")]);
    }
    const ready=spaces.every(name=>lists[name]?.stamp&&!lists[name].problem&&!lists[name].failed),found=extra.length||Object.values(rows).some(g=>g.length);
    for(const key of ["now","yours","next"])rows[key].sort(order);
    for(const key of ["done","parked","past"])rows[key].sort(latest);
    // A question that names no task stands here too, or the number above would say more than the list.
    const loose=s?calls(s)-new Set(rows.yours.map(([t])=>t.ask)).size:0,ask=loose>0?go("briefing/decide/"+space,tr`${loose} more ${many(loose,"question waits","questions wait")} for you →`,"ov-waiting"):"";
    const say_=Object.fromEntries(lanes);
    if(rows.now.length)parts.push(section("now",say_.now,rows.now));
    if(rows.yours.length||ask)parts.push(section("yours",say_.yours,rows.yours,{more:ask}));
    if(rows.next.length)parts.push(section("next",say_.next,rows.next,{few:query?FEW:5}));
    if(rows.done.length)parts.push(section("done",tr`Done today`,rows.done,{few:query?FEW:3}));
    // The newest message with everything that came of it, so that a request without a task is easy to see.
    const all=new Map((lists[space]?.tasks||[]).map(t=>[t.id,t])),said=(s&&lists[space]?.said||[]).map(m=>[m,m.tasks.map(id=>all.get(id)).filter(Boolean)]).filter(([,tasks])=>tasks.length);
    if(said.length)parts.push(section("said",tr`Your latest messages`,said.map(([m,tasks])=>[m,()=>asked.heard(m,space,tasks,listItem)]),{few:1}));
    if(rows.parked.length)parts.push(section("parked",say_.parked,rows.parked,{folded:true}));
    // What nobody asks about every day is one closed line at the end.
    const old=[rows.board.length&&section("board",tr`Other tasks that the project noted itself`,rows.board.sort(order)),rows.past.length&&section("past",tr`Finished earlier (7 days)`,rows.past)].filter(Boolean);
    if(old.length){
      const id="fold/"+(space||"all")+"/older",on=!!query||opened.has(id);
      if(!query)parts.push({key:(space||"all")+"/older",cls:"ov-group folded",html:`<h2 data-group="older"><button type="button" class="ov-fold" data-open="${id}" data-key="${id}" aria-expanded="${on}">${icon(on?"down":"right")}${tr`Older`}<i>${
        tr`${rows.board.length+rows.past.length} ${many(rows.board.length+rows.past.length,"task","tasks")}`}</i></button></h2>`});
      if(on)parts.push(...old);
    }
    if(extra.length)parts.push(section("reports",tr`Reports`,extra));
    if(s)parts.push({key:space+"/details",cls:"ov-group"+(opened.has("people/"+space)?"":" folded"),html:details(s)});
    if(query&&ready&&!found)parts.push({key:"none",cls:"ov-group",html:`<p class="empty">${tr`Nothing found for “${esc(query)}”. ${space?tr`Only ${esc(titles[space])} was searched. `:""}Tasks finished earlier are not here. The search in the sidebar can find them.`}</p>`});
    return parts;
  }
  function draw(){
    const cards=summary?.spaces.map(s=>({key:"card/"+s.space,cls:"ov-card",space:s.space,path:"tasks/"+s.space,html:card(s),still:!s.given?.lanes.now&&!calls(s)}));
    // Projects where nothing moves and nothing waits for the owner come last.
    const parts=!summary?[{key:"wait",cls:"ov-group",html:`<p class="empty">${esc(failed||tr`Loading…`)}</p>`}]:space||query?drawList():[{key:"all/people",cls:"ov-group",html:everyone()},...cards.filter(c=>!c.still),...cards.filter(c=>c.still)];
    if(failed&&summary)parts.unshift({key:"failed",cls:"ov-group",html:`<p class="gold">${tr`Disconnected. Previous results shown. Reload later.`}</p>`});
    const button=other(listItem);
    if(button)parts.push({key:"tongue",cls:"ov-tongue",html:button});
    body.classList.toggle("cards",!space&&!query);
    // The way to all sessions is always in view, with the same number as there.
    const due=fresh()&&summary.due||0;
    way.innerHTML=tr`Sessions`+(due?` · <b>${tr`${due} due for a change`}</b>`:"");
    patch(body,parts);
    jump();
  }
  // A tap on a number leads to its group, as soon as the list is there.
  function jump(){
    // A list that is known already is drawn before the page is in the document. Nothing can come into view there.
    const group=root.isConnected&&aim&&(space?lists[space]:summary)&&body.querySelector(`[data-group="${aim}"]`);
    if(!group)return;
    const fold=group.querySelector('[aria-expanded="false"]');
    if(fold){opened.add(fold.dataset.open);return draw();}
    aim="";
    root.led=true;  // The place of the last visit must not come back over it, see route() in ultra.js.
    group.scrollIntoView({block:"start"});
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
    if(e.target.closest("[data-crew]"))aim="people";
    const edit=e.target.closest("[data-staff]");
    if(edit){staffWindow(edit);return;}
    const flip=e.target.closest("[data-going]");
    if(flip){
      const project=flip.dataset.going,on=flip.getAttribute("aria-checked")!=="true",s=summary.spaces.find(s=>s.space===project);
      flip.disabled=true;
      api("going","POST",{space:project,on}).then(()=>{if(s)s.going={on};draw();refresh();},err=>{flip.disabled=false;document.querySelector("#notice").textContent=err.message;});
      return;
    }
    const needless=e.target.closest("[data-drop]"),lane=e.target.closest("button[data-lane]")?.dataset.lane;
    if(needless){
      needless.disabled=true;
      asked.drop(needless.dataset.space,{message:Number(needless.dataset.drop)}).then(done=>done?refresh():null)
        .catch(err=>{document.querySelector("#notice").textContent=err.message;}).finally(()=>{needless.disabled=false;});
      return;
    }
    // Marking text on a card is not a tap on it.
    if(String(getSelection())&&!e.target.closest("button,a"))return;
    const card=e.target.closest("[data-path]"),rest=e.target.closest("[data-open],[data-older]");
    // The tap also opens the page of the project, or the questions.
    if(lane&&lane!=="yours"){aim=lane;if(space)draw();}
    if(card&&!e.target.closest("button,a"))open(card.dataset.path);
    if(rest){const id=rest.dataset.open||"older/"+rest.dataset.older;opened.has(id)?opened.delete(id):opened.add(id);draw();}
  });
  draw();
  queueMicrotask(jump);
  // The page is in the document by the time this answers.
  refresh(root);
  return root;
}
