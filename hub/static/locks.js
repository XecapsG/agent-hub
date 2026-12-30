// The locks in Settings > Access: one line while nothing is stopped. Otherwise what is stopped, by which lock, and the switch beside it. See hub/locks.py.
import {serverNow} from "./clock.js";
import {english,formats,many,tr} from "./lang.js";
import {toRead} from "./shown.js";
import {targets} from "./targets.js";
import {ago,answer,esc} from "./ui.js";

const names={claude:"Claude",codex:"Codex"},hub=targets.find(t=>t.id==="host")?.title||"Hub";
const titles={tests:tr`Sealed tests`,users:tr`User data`,public:tr`The public website`,private:tr`Private records`,voice:tr`Other tools`,runtime:tr`The running program`,own:tr`Files the project lists itself`,
  other:tr`Other files`,projects:tr`Other projects`,place:tr`Other folder`,keys:tr`Keys and sign-ins`,hub:tr`The Hub’s own data`,home:tr`Other folders on this computer`,connectors:tr`Codex’s connectors and browser`,
  unclear:tr`Files that nobody can tell without looking inside`,alike:tr`Files that only have a name like a key`,orders:tr`Opened by your order in the chat`,admin:tr`Administrator rights`,safety:tr`Claude Code’s own safety check`};
const people={owner:tr`You`,claude:tr`Claude, controller of ${hub}`,codex:"Codex",program:tr`the program itself`,project:tr`the project’s own controller`,anthropic:"Anthropic"};
const things={write:tr`Can change the project’s files`,git:tr`Can commit with Git`,network:tr`The network answers`,service:tr`Can start services`,"program/codex":tr`Codex helpers ready and signed in`,"program/claude":tr`Claude helpers ready and signed in`,
  "program/neon":tr`Gemini helpers ready and signed in`,program:tr`Helper programs work`,places:tr`Free helper places`};
// What the owner should know before the tap, for each kind of lock.
const opens={tests:tr`Codex can then read the sealed tests and their answers. They can no longer be used to test Codex.`,users:tr`Codex can then read and change the users’ accounts and work.`,public:tr`Codex can then read and change how the public website goes online.`,
  voice:tr`Codex can then read and change the files of these tools.`,runtime:tr`Codex can then read and change what the running program keeps for itself.`};
const titleOf=lock=>titles[lock]||titles.other;

async function ask(body){
  return answer(fetch("/controller/locks",{method:"POST",mode:"same-origin",redirect:"error",cache:"no-store",
    headers:{"X-Hub":"1","Content-Type":"application/json"},body:JSON.stringify(body)}),tr`No connection. Please try again.`);
}
const date=since=>since?formats.date.format(new Date(since+"T12:00").getTime()):tr`unknown`;
const reason=f=>`<p>${esc((english?f.why:f.zh)||tr`No reason was written down.`)}</p><small>${tr`Closed by ${esc(people[f.who]||tr`unknown`)}`}${f.who==="program"?"":" · "+date(f.since)}</small>`;

function lockName(p,id){
  if(id?.startsWith("project:"))return p.locks.find(l=>l.id==="projects")?.rows.find(r=>r.id===id)?.name||titles.projects;
  return /^(path|file|once):/.test(id||"")?id.slice(5):titleOf(id);
}
function warning(p,id){
  if(id.startsWith("project:"))return tr`Codex can then read the files of ${esc(lockName(p,id))} but not change them. Its keys stay closed.`;
  if(id.startsWith("path:"))return tr`Codex can then read ${esc(id.slice(5))} but not change it. Keys inside stay closed.`;
  return opens[id]||tr`Codex can then read and change these files.`;
}
// One switch. Open is on. The tap to open asks once, the tap to close does it. `at`: the same lock can have a second switch beside what it stops.
function toggle(p,{id,open},at=""){
  const word=open?open.span==="always"?tr`Always open`:tr`Open for this duty`:tr`Closed`;
  return `<button type="button" class="lk-switch" role="switch" aria-checked="${!!open}" data-lock="${esc(id)}" data-at="${at}" aria-label="${esc(lockName(p,id))}"><i aria-hidden="true"></i><span>${word}</span></button>`;
}
function effect(p,lock){
  return (lock.open?.message?`<small class="lk-note">${tr`Opened by your message ${lock.open.message}.`}${lock.once?" "+tr`To be read only. It closes by itself when this turn ends.`:""}</small>`:lock.open?.ask?`<small class="lk-note">${tr`Opened by your decision on question ${lock.open.ask}. It also holds after a change of controller.`}</small>`:"")+pending(p,lock);
}
function pending(p,lock){
  if(lock.late)return `<small class="lk-note">${tr`The search for keys inside took too long, so it stays closed.`}</small>`;
  if(lock.waits)return `<small class="lk-note">${lock.open?tr`Opens by itself when the chat next rests.`:tr`Closes by itself when the chat next rests.`}</small>`;
  return lock.open&&p.holder!=="codex"?`<small class="lk-note">${tr`Opens when Codex takes over.`}</small>`:"";
}
const confirming=(p,id,asked,at="")=>asked&&asked.space===p.id&&asked.lock===id&&asked.at===at?`<div class="lk-ask" role="group"><p>${warning(p,id)} ${tr`What it reads goes to OpenAI.`}</p>
  <button type="button" class="primary" data-open="duty">${tr`For this duty`}</button><button type="button" class="soft" data-open="always">${tr`Always`}</button><button type="button" data-cancel>${tr`Cancel`}</button></div>`:"";
const line=(p,row,asked)=>`<div class="lk-line"><span>${esc(row.name)}</span>${row.switch?toggle(p,row):`<em>${tr`You closed it to Codex`}</em>`}</div>${effect(p,row)}${confirming(p,row.id,asked)}`;

function lockRow(p,lock,asked){
  const count=lock.count==null?"":` <small>${tr`${lock.count} ${many(lock.count,"place","places")}`}</small>`;
  const action=lock.switch?toggle(p,lock):lock.rows?"":`<em>${tr`Cannot be opened here`}</em>`;
  const keys=lock.group==="keys"?p.holder==="claude"?`<button type="button" class="soft" data-change>${tr`Choose files when changing the controller`}</button>`:
    `<small>${p.given.length?tr`${p.given.length} files were given this time. `:tr`No files were given this time. `}${tr`To give others, switch to Claude and back to Codex.`}</small>`:"";
  const paths=lock.paths.length?`<details class="lk-paths"><summary>${tr`Show file names`}</summary><ul>${lock.paths.map(path=>`<li>${esc(path)}</li>`).join("")}</ul></details>`:"";
  return `<li class="lk-lock" data-group="${esc(lock.group)}"><div class="lk-line"><b>${titleOf(lock.group)}${count}</b>${action}</div>${effect(p,lock)}${confirming(p,lock.id,asked)}
    ${lock.from.map(reason).join("")}${services(lock)}${(lock.rows||[]).map(row=>line(p,row,asked)).join("")}${keys}${paths}</li>`;
}
// The sandbox closes a place to Codex's own command line. A service of this account is no part of it.
const services=lock=>["tests","users","keys"].includes(lock.group)?`<small class="lk-note">${tr`This lock stops only Codex's own command line. Programs it starts as a service, and Claude, can still read this. For services there is only a rule: never use one to read what is closed.`}</small>`:"";
// Why something does not work, with the switch that helps beside it.
function cure(p,row,asked){
  if(row.lock){
    const lock=p.locks.find(l=>l.id===row.lock);
    return `<small>${tr`Stopped by this lock: ${esc(lockName(p,row.lock))}`}</small>${lock?.switch?toggle(p,lock,row.id)+confirming(p,row.lock,asked,row.id):""}`;
  }
  if(row.go==="accounts")return `<a href="#accounts">${tr`Open accounts`}</a>`;
  if(row.go)return `<a href="#${esc(row.go)}">${tr`Change the number of helpers`}</a>`;
  return `<small>${row.also?tr`It fails without limits too, so no lock causes it.`:tr`No lock was found that causes it. Please tell the ${hub} controller.`}</small>`;
}
function results(p,ai,asked){
  const rows=(p.check.ais[ai]?.rows||[]).filter(r=>r.ok!==null),bad=rows.filter(r=>!r.ok),good=rows.filter(r=>r.ok);
  if(!rows.length)return "";
  const word=r=>(things[r.id]||esc(r.id))+(r.limit!=null?` <small>${tr`${r.free} of ${r.limit}`}</small>`:"");
  return `<ul class="lk-results">${bad.map(r=>`<li data-ok="no"><i role="img" aria-label="${tr`No`}">✕</i><span>${word(r)}</span><div>${cure(p,r,asked)}</div></li>`).join("")}</ul>
    ${good.length?`<details class="lk-good"><summary>✓ ${tr`${good.length} things work`}</summary><ul class="lk-results">${good.map(r=>`<li data-ok="yes"><i aria-hidden="true">✓</i><span>${word(r)}</span></li>`).join("")}</ul></details>`:""}`;
}
const steps={start:tr`Getting ready…`,free:tr`Trying it without limits first…`,box:tr`Trying it in Codex’s sandbox, up to half a minute…`};
function verdict(p){
  const {busy,step,at,broken}=p.check,who=names[p.holder];
  if(busy)return `<p class="lk-verdict" role="status">${steps[step]||steps.start}</p>`;
  if(broken)return `<p class="lk-verdict" data-state="no">${tr`The last check did not finish. Please try again.`}</p>`;
  if(!at)return `<p class="lk-verdict">${tr`Not tried yet.`}</p>`;
  return `<p class="lk-verdict" data-state="${p.missing?"no":"yes"}">${p.missing?tr`${who}: ${p.missing} ${many(p.missing,"thing is","things are")} missing.`:tr`${who} can do everything a controller needs here.`} <small>${ago(at)}</small></p>`;
}
function hit(p,h,asked){
  const at=formats.time.format(h.at*1000),old=serverNow()/1000-h.at>72000,when=old?formats.day.format(h.at*1000):at,who=names[h.holder];
  const said=h.what?tr`${who} could not do this at ${when}: ${toRead(h.what,p.id)}`:tr`${who} was stopped by a sealed test at ${when}`;
  const why=h.lock?tr`Stopped by this lock: ${esc(lockName(p,h.lock))}`:h.holder==="claude"?tr`The Hub does not lock Claude. Most likely it was Claude Code’s own safety check, or it needs an administrator.`:tr`No lock was found that causes it. Please tell the ${hub} controller.`;
  return `<li class="lk-hit"><p>${said}${h.times>1?` <small>${tr`${h.times} times`}</small>`:""}</p><small>${why}</small>
    <div class="lk-line">${h.switch?toggle(p,{id:h.lock,open:h.open},"hit"+h.id):""}<button type="button" data-done="${h.id}">${tr`Got it`}</button></div>${h.switch?confirming(p,h.lock,asked,"hit"+h.id):""}</li>`;
}
function other(p,asked){
  const codex=p.check.ais.codex;
  if(p.holder!=="claude"||!codex||p.check.busy)return "";
  const bad=codex.rows.filter(r=>r.ok===false).length;
  return `<div class="lk-other"><p>${bad?tr`With Codex: ${bad} ${many(bad,"thing","things")} missing.`:tr`With Codex: everything works too.`}</p>${bad?results(p,"codex",asked):""}</div>`;
}
const scopes={none:tr`You set this project to Claude only.`,new:tr`Codex has never led this project. Its locks appear here after the first change.`};

function block(p,asked,open){
  const claude=p.holder==="claude",mine=claude?p.locks.filter(l=>l.id==="admin"):[];
  const safety={id:"safety",group:"safety",count:null,from:[p.safety],paths:[],switch:false};
  const list=(title,locks,key)=>locks.length?`<details class="lk-list" data-list="${key}"${open.has(p.id+"/"+key)?" open":""}><summary>${title} <small>${locks.length}</small></summary><ul>${locks.map(l=>lockRow(p,l,asked)).join("")}</ul></details>`:"";
  return `<section class="lk-project" data-project="${esc(p.id)}"><div class="lk-head"><h3>${esc(p.title)}</h3><small>${tr`${names[p.holder]} leads`}</small>
      <button type="button" class="soft" data-try${p.check.busy?" disabled":""}>${p.check.busy?tr`Trying…`:tr`Try it now`}</button></div>
    ${verdict(p)}${tight(p)}${p.hits.length?`<ul class="lk-hits">${p.hits.map(h=>hit(p,h,asked)).join("")}</ul>`:""}
    ${results(p,p.holder,asked)}${other(p,asked)}
    ${scopes[p.scope]?`<p class="lk-scope">${scopes[p.scope]}</p>`:""}
    ${claude?list(tr`Closed to Claude`,[...mine,safety],"claude"):""}
    ${p.scope==="full"?list(tr`Closed to Codex`,p.locks,"codex"):""}</section>`;
}

const stopped=p=>p.missing>0;
// Codex takes all limits of a project in one piece of a fixed length. Past it no Codex starts there.
const tight=p=>p.room?.near?`<p class="lk-verdict" data-state="no">${p.room.left?tr`Codex's list of limits has used ${p.room.percent}% of its maximum. After about ${p.room.left} more ${many(p.room.left,"place","places")}, Codex cannot start here.`:
  tr`Codex's list of limits is over its maximum. Codex cannot start here.`}</p>`:"";
// The state of all projects in one line, for the first screen of the settings.
export async function locksLine(){
  const {projects}=await ask({op:"list"}),wrong=projects.filter(stopped),near=projects.filter(p=>p.room?.near),named=list=>list.map(p=>p.title).join(tr`, `);
  return wrong.length?{wrong:true,text:tr`${named(wrong)}: something is blocked`}:near.length?{wrong:true,text:tr`${named(near)}: Codex's list of limits is nearly full`}:tr`All fine. Nothing is blocked`;
}
// `wanted`: the project of the address. It stands on top with its lists open.
export function locksView(wanted,{sheet,toast,guarded}){
  const root=document.createElement("div"),open=new Set(wanted?[wanted+"/codex"]:[]);
  root.id="locks";
  root.innerHTML=`<small>${tr`Loading…`}</small>`;
  let data=null,asked=null,timer=0,turn=0;
  const here=()=>sheet.open&&root.isConnected;
  function draw(){
    const held=root.contains(document.activeElement)?document.activeElement:null,key=held&&["data-lock","data-try","data-done"].map(n=>held.getAttribute(n)!=null&&`[${n}="${CSS.escape(held.getAttribute(n))}"]`).find(Boolean),
      from=held?.closest("[data-project]")?.dataset.project;
    // Folds that the owner opened stay open.
    const folds=new Set([...root.querySelectorAll("details[open]:not(.lk-list)")].map(where));
    const first=data.projects.filter(p=>p.id===wanted||stopped(p)||p.room?.near||p.check.busy).sort((a,b)=>(b.id===wanted)-(a.id===wanted)),rest=data.projects.filter(p=>!first.includes(p));
    const some=list=>list.map(p=>block(p,asked,open)).join("");
    root.innerHTML=(data.projects.some(stopped)?"":`<p class="lk-fine">${tr`All fine. Nothing is blocked`}</p>`)+some(first)+
      (rest.length?`<details class="lk-list lk-more" data-list="more"${open.has("/more")?" open":""}><summary>${tr`More`}</summary><p class="lk-lead">${tr`What each controller cannot open. Only you can open a lock, no AI can.`}</p>${open.has("/more")?some(rest):""}</details>`:"");
    for(const el of root.querySelectorAll("details:not(.lk-list)"))if(folds.has(where(el)))el.open=true;
    if(asked)root.querySelector(".lk-ask .primary")?.focus({preventScroll:true});
    else if(key)root.querySelector(`[data-project="${CSS.escape(from||"")}"] ${key}`)?.focus({preventScroll:true});
    clearTimeout(timer);
    if(data.projects.some(p=>p.check.busy||p.locks.some(l=>l.waits||l.rows?.some(r=>r.waits))))timer=setTimeout(()=>here()&&!asked&&load({op:"list"}).catch(()=>{}),2000);
  }
  const where=el=>(el.closest("[data-project]")?.dataset.project||"")+"/"+(el.closest("[data-group]")?.dataset.group||"")+"/"+el.className;
  async function load(body){
    const mine=++turn,found=await ask(body);
    if(mine!==turn||!here())return;
    data=found;
    draw();
  }
  root.addEventListener("toggle",event=>{
    const el=event.target;
    if(!el.classList?.contains("lk-list"))return;
    const key=(el.closest("[data-project]")?.dataset.project||"")+"/"+el.dataset.list;
    if(open.has(key)===el.open)return;
    if(el.open)open.add(key);else open.delete(key);
    if(key==="/more")draw();
  },true);
  root.onclick=event=>{
    const button=event.target.closest("button");
    if(!button)return;
    const space=button.closest("[data-project]").dataset.project,p=data.projects.find(one=>one.id===space);
    if("cancel" in button.dataset){asked=null;draw();return;}
    if("change" in button.dataset){
      document.dispatchEvent(new CustomEvent("duty",{detail:{target:space,done:()=>{},full:true}}));
      return;
    }
    if(button.dataset.lock&&button.getAttribute("aria-checked")==="false"){
      asked={space,lock:button.dataset.lock,at:button.dataset.at};
      draw();
      return;
    }
    guarded(async()=>{
      if("try" in button.dataset)await load({op:"try",space});
      else if(button.dataset.done)await load({op:"done",space,hit:Number(button.dataset.done)});
      else if(button.dataset.lock){await load({op:"close",space,lock:button.dataset.lock});toast(tr`Closed.`);}
      else if(button.dataset.open){
        const {lock}=asked;
        asked=null;
        await load({op:"open",space,lock,span:button.dataset.open});
        toast(p.holder==="codex"?tr`Opened. It takes effect when the chat next rests.`:tr`Opened. It takes effect when Codex takes over.`);
      }
    })({currentTarget:button});
  };
  load({op:"list"}).catch(error=>{root.textContent=error.message;});
  return root;
}
