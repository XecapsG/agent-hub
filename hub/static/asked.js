// Is it moving? What the page Tasks and the page of one task say about it: the step it is at, roughly when, or why nobody is on it, and the result.
// Its styles stand at the end of overview.css. See hub/moving.py and hub/asked.py. The times are what the controller expects, so they say "about".
import {serverNow} from "./clock.js";
import {formats,tr} from "./lang.js";
import {toRead} from "./shown.js";
import {sayThis} from "./floating.js";
import {reportLinks} from "./places.js";
import {answer,api,esc,patience,when} from "./ui.js";

const efforts={low:"Low",medium:"Medium",high:"High",xhigh:"Very high",max:"Max",ultra:"Ultra",persistent:"Persistent"};
const LATE=120,LONG=240,OWNER_SAID="The owner no longer needs this.";
const seconds=()=>serverNow()/1000,midnight=at=>new Date(at*1000).setHours(0,0,0,0);
const clock=at=>midnight(at)===midnight(seconds())?formats.time.format(at*1000):when(at);
const go=(path,html,cls="soft")=>`<button type="button" class="${cls}" data-go="${esc(path)}">${html}</button>`;

export const ended=t=>["done","dropped"].includes(t.group);
const begun=t=>t.group!=="queued";
const guess=t=>!begun(t)&&t.starts||t.ends;
const isLate=g=>!!g?.at&&seconds()-g.at>LATE;
function moment(g){
  const ahead=Math.round((midnight(g.at)-midnight(seconds()))/864e5);
  const day=ahead===1?tr`tomorrow`:ahead?formats.date.format(g.at*1000):"";
  return g.day?day||(g.day==="tonight"?tr`tonight`:tr`Today`):[day,formats.time.format(g.at*1000)].filter(Boolean).join(" ");
}
// "about 19:30", "after the merge", "later than planned".
export function roughly(t,read){
  const g=guess(t),starts=g===t.starts;
  if(!g)return "";
  if(isLate(g))return `<b class="as-late">${tr`Later than planned (${moment(g)})`}</b>`;
  const text=g.at?esc(moment(g)):read(g.words);
  if(!g.at||g.day)return starts?tr`Begins: ${text}`:tr`Done: ${text}`;
  return starts?tr`Begins about ${text}`:tr`Done about ${text}`;
}
export const stepOf=(t,read)=>t.step?tr`Step ${t.step} of ${t.steps}: ${read(t.doing)}`:"";
const far=r=>`${r.done} / ${r.total} ${esc(r.unit)}`;
// What a row says below its title: whether it moves, and if not, why, and the effort that the owner chose for it alone.
export const facts=(t,read,ago)=>[...state(t,read,ago),t.effort&&tr`Effort you chose: ${efforts[t.effort]||t.effort}`];
// The five words and the reasons come from hub/moving.py. `ago` draws a moment that the page keeps true: moved, done, still or since.
function state(t,read,ago){
  const step=stepOf(t,read),seen=t.seen||t.at,note=t.note?read(t.note):"";
  if(t.lane==="now")return [t.runs?.moves?tr`Runs by itself, ${far(t.runs)}`:t.why==="likely"?tr`The controller is busy, most likely with this`:ago(seen,"moved"),step,roughly(t,read)];
  if(t.lane==="yours")return [step];
  if(t.lane==="done")return [t.group==="done"&&ago(t.at,"done")];
  return {needless:()=>[tr`You said it is no longer needed. The controller will close it`],later:()=>[tr`You put it off`],held:()=>[note?tr`Put aside by the controller: ${note}`:tr`Put aside by the controller, no reason given`,ago(t.at,"since")],
    still:()=>[tr`Put aside by itself, nobody touched it`,ago(seen,"still"),step],
    answered:()=>[tr`You have answered, its controller goes on`],ask:()=>[tr`The controller has not asked you yet, nothing to do for you`],after:()=>[note?tr`First: ${note}`:tr`Something else comes first`],
    check:()=>[tr`Made, still to be checked`],stopped:()=>[tr`Stopped at ${far(t.runs)}`,ago(t.runs.at||seen,"moved")],
    begun:()=>[tr`Begun, nobody is on it now`,step,ago(seen,"moved")]}[t.why]?.()||[t.starts?roughly(t,read):tr`Not begun`];
}
// Why it was dropped, or what came of it.
export const outcome=(text,read)=>text===OWNER_SAID?tr`You said it is no longer needed`:text?read(text):"";
/** A message that its controller had the chance to arrange and did not. */
export const forgotten=(m,space)=>`<div class="as-new">${go(`briefing/tasks/${space}/${m.id}`,`<small><b>${tr`Not arranged by the controller`}</b><span>${esc(clock(m.at))}</span></small><span class="as-words">${esc(m.text)||tr`(no text)`}</span>`,"as-open")}
  <button type="button" class="soft" data-drop="${m.id}" data-space="${esc(space)}">${tr`No longer needed`}</button></div>`;

/** What the controller read as no work at all. The owner sees when that is wrong. */
export const needless=(m,space,item)=>(m.nothing||[]).map(text=>`<p class="as-needless">${tr`Not a task`} · ${toRead(text,space,{item})}</p>`).join("");

/** One message and everything that came of it. Whatever does not stand below it is missing. */
export function heard(m,space,tasks,item){
  const [first]=tasks;
  return `<div class="as-heard">${go(`briefing/tasks/${space}/${m.id}`,`<small><span>${tr`You said · ${esc(clock(m.at))}`} →</span></small><span class="as-words">${esc(m.text)||tr`(no text)`}</span>`,"as-open")}
    <div class="as-others"><h3>${tr`Tasks from this message: ${tasks.length}`}</h3>${tasks.map(t=>go(`task/${space}/${t.id}`,`${ended(t)?"✓ ":""}${t.title?toRead(t.title,space,{item}):esc(t.id)}`)).join("")}${needless(m,space,item)}${
      sayThis(space,tr`Task “${first.id} · ${first.title}” from my message ${m.id}, this is missing:`,tr`Something is missing`)}</div></div>`;
}

export async function drop(target,what,title){
  if(!confirm(what.message?tr`No longer need this message? The controller stops what came from it and keeps what is done.`:tr`No longer need “${title}”? The controller stops it and keeps what is done.`))return false;
  await answer(fetch("/controller/drop",{method:"POST",mode:"same-origin",redirect:"error",cache:"no-store",signal:patience(),
    headers:{"X-Hub":"1","Content-Type":"application/json"},body:JSON.stringify({target,...what})}),tr`Not sent. Try again.`);
  return true;
}

// ---- on the page of one task

/** The word for a task, the same as in Tasks. */
export const standing=g=>g.state==="dropped"?tr`Dropped`:({now:tr`In progress`,yours:tr`Waiting for you`,next:tr`Next`,parked:tr`Parked`})[g.moving?.lane]||tr`Finished`;

// Which effort: the owner's choice for this task, or that of the controller. It goes before the effort of a helper's place.
function choice(g,working){
  if(!g.levels)return "";
  if(!g.levels.length&&!g.effort)return "";
  const all=[...g.levels,...g.effort&&!g.levels.some(l=>l.id===g.effort)?[{id:g.effort,missing:true}]:[]];
  const other=g.effort&&working.find(r=>r.effort&&r.effort!==g.effort);
  const note=all.some(l=>l.missing)?tr`The AI that does this has no such level.`:other?tr`Whoever does this now works with ${efforts[other.effort]||other.effort}.`:g.effortTold===false?tr`The controller hears it with your next message.`:"";
  return `<label class="as-effort"><span>${tr`Reasoning effort`}</span><select data-as-effort><option value="">${tr`The controller decides`}</option>${all.map(l=>`<option value="${esc(l.id)}"${l.id===g.effort?" selected":""}>${
    esc(efforts[l.id]||l.id)}${l.only?tr` (${esc(l.only)} only)`:""}</option>`).join("")}</select><small role="status">${note}</small></label>`;
}

const marks={done:tr`Finished`,now:tr`Now`,later:tr`Later`};
export function block(t,who,ago){
  const g=t.given,item=`task/${t.space}/${t.id}`,read=text=>toRead(text,t.space,{item});
  const named=owner=>/^$|^host$|^[\w.-]+:/.test(owner)?esc(who(owner)):read(owner);
  const origin=t.thread?.find(i=>i.kind==="origin"),closed=["done","dropped"].includes(g.state),plan=g.plan||{},steps=plan.steps||[];
  const now={...g.moving,steps:steps.length,step:plan.step,doing:steps[Math.max(0,plan.step-1)]?.text,starts:plan.starts,ends:plan.ends};
  const at=closed?steps.length+1:plan.step||0,mark=n=>g.state==="done"||n<at?"done":n===at?"now":"later";
  const words=origin?.text||"",long=words.length>LONG||words.split("\n").length>6;
  const said=origin?`<div class="as-said">${go(`briefing/tasks/${t.space}/${origin.id}`,tr`You said · ${esc(clock(origin.at))}`+" →","as-from")}<p class="as-words" ${long?"data-short":""}>${esc(words)||tr`(no text)`}</p>${long?`<button type="button" class="soft" data-as-all aria-expanded="false">${tr`Show all`}</button>`:""}</div>`:"";
  const line=closed||!g.moving?.lane?[]:facts(now,read,ago).filter(Boolean),question=now.ask?go(`briefing/decide/${t.space}/${now.ask}`,tr`Decide`,"ov-decide"):"";
  const list=steps.length?`<ol class="as-steps">${steps.map((s,i)=>{const m=g.state==="dropped"&&i+1>=(plan.step||0)?"later":mark(i+1);return `<li data-mark="${m}"><i>${marks[m]}</i><span><b>${read(s.text)}</b><small>${named(s.who||t.owner||"")}</small></span></li>`;}).join("")}</ol>`:"";
  const result=g.state==="dropped"||g.result||g.links.length?`<div class="as-result"><b>${g.state==="dropped"?tr`Dropped`:tr`Result`}</b><p>${outcome(g.said?OWNER_SAID:g.result,read)}</p>${reportLinks({id:t.id,links:g.links,base:`/tasks/${t.space}/${t.id}`},t.space,item)}</div>`:"";
  const came=(g.came||[]).map(text=>`<small class="as-before">${tr`Result before: ${read(text)}`}</small>`).join("");
  const missing=origin?sayThis(t.space,tr`Task “${t.id} · ${t.title}” from my message ${origin.id}, this is missing:`,tr`Something is missing`):"";
  const needless=closed||g.leaving?"":`<button type="button" class="soft" data-as-drop>${tr`No longer needed`}</button>`;
  const others=g.others.length?`<div class="as-others"><h3>${tr`${g.others.length} more from the same message`}</h3>${g.others.map(o=>go(`task/${t.space}/${o.id}`,`${["done","dropped"].includes(o.state)?"✓ ":""}${o.title===o.id?esc(o.id):read(o.title)}`)).join("")}</div>`:"";
  const before=g.before?.length?`<small class="as-before">${tr`Title before: ${read(g.before[0])}`}</small>`:"";
  return `${before}${said}${line.length?`<p class="as-now">${line.map(l=>`<span>${l}</span>`).join("")}</p>`:""}${question}${list}${result}${came}${choice(g,t.working?.()||[])}<div class="as-acts">${needless}${missing}</div>${others}`;
}
/** Draws the block, takes its taps and keeps it true while the page is open. */
export function follow(box,t,{who,ago,changed,toast,again}){
  let last="",full=false;
  const draw=()=>{
    const html=block(t,who,ago);
    if(html!==last){last=box.innerHTML=html;unfold();}
  };
  const unfold=()=>{
    const p=box.querySelector(".as-words"),button=box.querySelector("[data-as-all]");
    if(!button)return;
    p.toggleAttribute("data-short",!full);button.hidden=!full&&p.scrollHeight<=p.clientHeight+1;button.textContent=full?tr`Show less`:tr`Show all`;button.setAttribute("aria-expanded",full);
  };
  box.onclick=async e=>{
    if(e.target.closest("[data-as-all]")){full=!full;return unfold();}
    const button=e.target.closest("[data-as-drop]");
    if(!button)return;
    button.disabled=true;
    try{if(await drop(t.space,{id:t.id},t.title))changed();}
    catch(err){toast(err.message);}
    finally{button.disabled=false;}
  };
  box.onchange=async e=>{
    const select=e.target.closest("[data-as-effort]");
    if(!select)return;
    select.disabled=true;
    try{const saved=await api("effort","POST",{space:t.space,task:t.id,effort:select.value});t.given.effort=saved.effort;t.given.effortTold=saved.told;}
    catch(err){toast(err.message);}
    last="";draw();box.querySelector("[data-as-effort]")?.focus();
  };
  draw();
  const timer=setInterval(async()=>{
    if(!box.isConnected)return clearInterval(timer);
    if(document.hidden)return;
    try{const next=await again();t.given=next.given;t.thread=next.thread;if(box.isConnected)draw();}catch{/* The next round asks again. */}
  },20000);
}
