// Sessions: how long each agent has worked, how often its context was compacted, how full it is. Sorted, and filtered by who needs a change.
// The limits and the verdict come with the answer. Unknown is said as such and never counts as fine.
// Controllers and agents with a chat go on, so they can hand over to a new session. A worker ends with its task and stands in a list of
// its own. One that reached the limit all the same is replaced by its controller, see relieve() in overview.js.
import {serverNow} from "./clock.js";
import {english,formats,large,many,roundPercent,say,tr} from "./lang.js";
import {ago,api,contextPercent,esc,hours,when} from "./ui.js";
import {face} from "./faces.js";
import {relieve,who} from "./overview.js";
import {toRead} from "./shown.js";

const levels={fresh:tr`Handover due`,watch:tr`Watch`,fine:tr`Fine`},roles={controller:tr`Controller`,agent:"Agent",worker:tr`Worker`,reviewer:tr`Review`};
const states={busy:tr`In progress`,idle:tr`Idle`,gone:tr`Ended`},PERIOD=20000;
const tokens=n=>n>=(english?1e3:1e4)?large(n,Math.round):String(n);
const unknown='<i class="hs-none">'+tr`unknown`+"</i>";
// Counting began after the session did, so its earlier part is missing.
const least=(s,text)=>(s.since?(tr`at least`+" "):"")+text;
const nice=s=>{
  const claude=s.model?.match(/^claude-([a-z])([a-z]*)-(\d+)-(\d+)/),gpt=s.model?.match(/^gpt-([\d.]+)-([a-z])([a-z]*)$/);
  return claude?`${claude[1].toUpperCase()+claude[2]} ${claude[3]}.${claude[4]}`:gpt?`GPT-${gpt[1]} ${gpt[2].toUpperCase()+gpt[3]}`:
    esc(s.model||{claude:"Claude",codex:"Codex"}[s.provider]||s.provider||"");
};
const orders={
  // After the tired ones the owner's own chats. Otherwise the server's order stays.
  need:[tr`Handover first`,s=>s.level==="fresh"?0:s.level==="watch"?1:2],
  worked:[tr`Time worked`,s=>s.worked==null?1:-s.worked],
  compactions:[tr`Compactions`,s=>s.compactions==null?1:-s.compactions],
  used:[tr`Context`,s=>contextPercent(s)==null?1:-contextPercent(s)],
  sign:[tr`Last active`,s=>s.sign==null?1:-s.sign]
};
const chosen={order:"need",level:""};
const stays=s=>!!s.chat||s.role==="controller"||s.role==="agent";

function reason(s,limits,unit){
  const level=s.level,limit=limits?.[level]||{},from=value=>!value?"":level==="fresh"?tr`, and a handover is due at ${value}`:tr`, worth watching from ${value}`;
  const words={
    worked:()=>tr`Worked ${least(s,hours(s.worked))}${from(limit.worked&&hours(limit.worked))}`,
    compactions:()=>tr`Compacted ${(s.since||english?"":" ")+least(s,tr`${s.compactions} ${many(s.compactions,"time","times")}`)}${from(limit.compactions&&tr`${limit.compactions} ${many(limit.compactions,"time","times")}`)}`,
    used:()=>tr`Context is at ${unit==="tokens"?tokens(s.used):roundPercent(contextPercent(s))+"%"}${from(limit.used&&(unit==="tokens"?tokens(limit.used):roundPercent(100*limit.used)+"%"))}`};
  return (s.reasons||[]).filter(r=>words[r]).map(r=>words[r]()).join(tr`; `);
}
// A chat may prepare early. A worker only when the limit is reached.
const ways=s=>s.state==="gone"||!["fresh",...stays(s)?["watch"]:[]].includes(s.level)?"":relieve({...s,chat:stays(s)&&(s.chat||s.space)});

export async function healthPage({projects,agents}){
  const root=document.createElement("div");
  root.className="workspace hs-page";
  root.innerHTML=`<details class="hs-guide"><summary>${tr`When to hand over`}</summary><p>${tr`Each time the context is compacted, rules that were only said in the chat can get lost, so put important ones into the brief or a task. Sessions that reach the limit are marked here. Whether to switch is up to you.`}</p></details>
    <p class="hs-warning" hidden></p>
    <p class="hs-warning hs-cloud" hidden><button type="button" class="soft" data-go="settings/cloud">${tr`No confirmed cloud copy in three days, or sign-in needed. Check Settings.`}</button></p>
    <p class="hs-warning hs-copy" hidden>${tr`No verified second copy in the past two days. Check the backup disk.`}</p>
    <section class="hs-connected" hidden><h2>${tr`Project-run chats`}</h2>
      <p>${tr`Prepare anytime. Confirm in chat when work ends.`}</p>
      <div class="hs-connected-list"></div><small role="status"></small></section>
    <div class="hs-tools"><div class="hs-pick" role="group" aria-label="${tr`Show only`}"></div><div class="hs-pick" role="group" aria-label="${tr`Sort by`}">${Object.entries(orders).map(([key,[name]])=>`<button type="button" data-order="${key}">${name}</button>`).join("")}</div></div>
    <section class="hs-part"><h2>${tr`Controllers and permanent agents`}&nbsp;<i></i></h2><p>${tr`Ongoing chats can hand over after repeated compactions.`}</p><div class="hs-list"></div></section>
    <section class="hs-part"><h2>${tr`Workers and reviewers`}&nbsp;<i></i></h2><p>${tr`These sessions end with the task. The controller can replace one that was compacted too often.`}</p><div class="hs-list"></div></section>
    <p class="empty" hidden>${tr`No running sessions found.`}</p>
    <details class="hs-more" hidden><summary></summary><div class="hs-list"></div></details><details class="hs-more" hidden><summary></summary><div class="hs-list"></div></details>`;
  const pick=root.querySelector(".hs-pick"),parts=root.querySelectorAll(".hs-part"),empty=root.querySelector(".empty"),[blank,gone]=root.querySelectorAll(".hs-more");
  const folded=new Map();
  const fold=(box,name,rows)=>{
    box.hidden=!rows.length;
    box.firstElementChild.textContent=`${name} · ${rows.length}`;
    const paint=()=>{
      const html=box.open?rows.sort((a,b)=>(b.sign||0)-(a.sign||0)).map(row).join(""):"";
      if(folded.get(box)!==html){box.lastElementChild.innerHTML=html;folded.set(box,html);}
    };
    box.ontoggle=paint;
    paint();
  };
  const warning=root.querySelector(".hs-warning");
  let data=await api("health/sessions"),drawn="",failed=false;
  if(data.lacks)empty.textContent=say(data.lacks);
  const connected=root.querySelector(".hs-connected");
  let shownChats="",sending=false;
  function renderChats(){
    if(!connected)return;
    const rows=(data.connected||[]).filter(s=>projects[s.parent]);
    const key=JSON.stringify(rows);
    if(key===shownChats||sending)return;
    shownChats=key;connected.hidden=!rows.length;
    if(!rows.length)return;
    const status={idle:tr`Idle`,busy:tr`Working`,unknown:tr`Status unknown`,offline:tr`Disconnected`,
      preparing:tr`Preparing handover`,ready:tr`Waiting for your confirmation`,confirmed:tr`Confirmed, waiting to switch`,
      starting:tr`Switching sessions`,failed:tr`Handover incomplete. Duty unconfirmed. Check the current controller.`,done:tr`New session in place`,cancelled:tr`Handover cancelled.`};
    connected.querySelector(".hs-connected-list").innerHTML=rows.map(s=>{
      const canPrepare=["idle","failed","cancelled","done"].includes(s.phase)||s.blocked==="changed";
      const stage=s.blocked==="changed"?tr`New message arrived. No switch made. Prepare the handover again.`:s.phase==="idle"?"":status[s.phase];
      const chat=`chat/${esc(s.id)}`;
      const label=s.phase==="ready"&&!s.blocked?tr`Confirm in chat`:tr`View handover`;
      return `<article class="panel" data-space="${esc(s.parent)}">
        <button type="button" data-go="${chat}" class="hs-connected-name"><b>${esc(s.title)}</b>
          <small>${esc(projects[s.parent])} · ${esc(s.ai)} · ${status[s.link]||status.unknown}</small>
          ${stage?`<small class="hs-stage">${stage}</small>`:""}</button>
        ${canPrepare?`<button type="button" class="soft" data-prepare="${esc(s.id)}">${s.blocked==="changed"?tr`Prepare again`:tr`Hand over to a new session`}</button>`:
        `<button type="button" class="soft" data-go="${chat}">${label}</button>`}</article>`;
    }).join("");
  }
  root.addEventListener("click",async event=>{
    const b=event.target.closest("[data-prepare]");
    if(!b||sending)return;
    const s=data.connected?.find(item=>item.id===b.dataset.prepare);
    if(!s||!confirm(tr`Ask the project controller to prepare a handover for ${s.title}? This session will continue until you confirm the switch.`))return;
    sending=true;b.disabled=true;
    const tip=connected.querySelector('[role="status"]');
    tip.textContent="";
    try{
      const res=await fetch("/controller/bridge-change",{method:"POST",mode:"same-origin",redirect:"error",
       headers:{"X-Hub":"1","Content-Type":"application/json"},signal:AbortSignal.timeout?.(15000),
       body:JSON.stringify({target:s.id,op:"prepare",version:s.version})});
      if(!res.ok)throw Error();
      const next=await res.json();
      // Discard a background refresh begun before this action.
      received=++sent;
      if(!root.isConnected)return;
      const item=data.connected?.find(item=>item.id===s.id);
      if(item)Object.assign(item,next);
      tip.textContent=tr`The project controller was asked to prepare a handover. Switching still needs your confirmation.`;
    }catch{tip.textContent=tr`Handover unconfirmed. Check the latest handover status.`;}
    finally{sending=false;b.disabled=false;renderChats();}
  });
  const where=s=>s.chat&&agents.has(s.chat)?projects[agents.get(s.chat).parent]:projects[s.space]||(s.space?tr`${esc(s.space)} (closed)`:tr`another folder`);
  const task=s=>`<button type="button" class="hs-task" data-go="task/${esc(s.space)}/${esc(s.task)}">${esc(s.task)}</button>`;
  function row(s){
    const part=contextPercent(s),why=reason(s,data.limits,data.limits?.unit),level=levels[s.level];
    const program=s.program,old=program?.state==="older"||program?.state==="older than this check";
    const note=old?(program.started?tr`This chat’s program has run since ${formats.day.format(program.started*1000)}. Repairs take effect after a restart.`:tr`This chat’s program predates this check. Repairs take effect after a restart.`):"";
    return `<article class="hs-row panel" data-space="${esc(s.space)}" data-role="${esc(s.role)}" data-level="${esc(s.level||"unknown")}">
      ${face(s.model||s.provider||"",s.task?`task/${s.space}/${s.task}`:s.chat||s.role==="controller"?"chat/"+(s.chat||s.space):"")}
      <div class="hs-who"><b>${s.task===s.name?task(s):!stays(s)&&s.name?.includes(":")?esc(who(s.name)):toRead(say(s.name),s.space)}<i class="hs-role">${esc(roles[s.role]||"")}</i></b><small>${[where(s)!==s.name&&where(s),nice(s),s.effort?esc(s.effort):tr`Effort:`+" "+tr`not stated`,states[s.state]||tr`Status unknown`].filter(Boolean).join(" · ")}${s.task&&s.task!==s.name?" · "+task(s):""}</small></div>
      <dl><div><dt>${tr`Running since`}</dt><dd>${s.started==null?unknown:`<time title="${esc(when(s.started))}">${esc(formats.day.format(s.started*1000))}</time>`}</dd></div>
        <div><dt>${tr`Worked`}</dt><dd>${s.worked==null?unknown:least(s,hours(s.worked))}</dd></div>
        <div title="${(s.compacted||[]).map(at=>esc(when(at))).join("\n")}"><dt>${tr`Compacted`}</dt><dd>${s.compactions==null?unknown:least(s,tr`${s.compactions} ${many(s.compactions,"time","times")}`)}</dd></div>
        <div><dt>${tr`Context`}</dt><dd>${part==null?s.used==null?unknown:tokens(s.used):`<meter min="0" max="1" value="${Math.min(1,part/100)}"></meter>${roundPercent(part)}%`}</dd></div>
        <div><dt>${tr`Last active`}</dt><dd>${s.sign==null?unknown:ago(s.sign)}</dd></div></dl>
      <div class="hs-end"><i class="hs-level" title="${level?"":tr`Not enough records, which does not mean all is well`}">${level||tr`Not known yet`}</i>${projects[s.space]?ways(s):""}</div>
      ${why?`<p>${esc(why)}</p>`:""}${note?`<small class="hs-program">${esc(note)}</small>`:""}</article>`;
  }
  function showWarning(){
    root.querySelector(".hs-cloud").hidden=!data.cloud_late;
    root.querySelector(".hs-copy").hidden=!data.copy_late;
    if(warning){
      const age=serverNow()/1000-data.at;
      const stale=failed||!data.at||age< -30||age>90;
      warning.hidden=!stale&&data.codex_ok!==false;
      if(!warning.hidden)warning.innerHTML=(stale?tr`Data unavailable. Content not updated. Reload later.`:tr`Session list unavailable. Status unknown. Reload later.`)+(data.at?" · "+ago(data.at):"");
    }
  }
  function draw(){
    showWarning();
    renderChats();
    // Sessions without a single number would bury the others.
    const bare=s=>s.worked==null&&s.compactions==null&&s.used==null&&!s.chat;
    const open=data.sessions.filter(s=>s.state!=="gone"),live=open.filter(s=>!bare(s)),of=level=>live.filter(s=>s.level===level);
    fold(blank,tr`Seen, but without numbers`,open.filter(bare));
    fold(gone,tr`Ended in the last day`,data.sessions.filter(s=>s.state==="gone"));
    empty.hidden=!!open.length;
    if(chosen.level&&!of(chosen.level).length)chosen.level="";
    const order=orders[chosen.order][1],by=(a,b)=>order(a)-order(b);
    const choice=(level,name,n)=>`<button type="button" data-level="${level}" aria-pressed="${chosen.level===level}"${n?"":" disabled"}>${name}<i>${n}</i></button>`;
    const rows=(chosen.level?of(chosen.level):live).sort(by),part=on=>rows.filter(s=>stays(s)===on).map(row);
    const html=[choice("",tr`All`,live.length)+choice("fresh",levels.fresh,of("fresh").length)+choice("watch",levels.watch,of("watch").length),
      [part(true),part(false)]];
    for(const b of root.querySelectorAll("[data-order]"))b.setAttribute("aria-pressed",b.dataset.order===chosen.order);
    if(drawn===JSON.stringify(html))return;
    drawn=JSON.stringify(html);
    pick.innerHTML=html[0];
    html[1].forEach((cards,n)=>{parts[n].hidden=!cards.length;parts[n].querySelector("h2 i").textContent=cards.length;parts[n].lastElementChild.innerHTML=cards.join("");});
  }
  root.addEventListener("click",e=>{
    const level=e.target.closest("button[data-level]"),order=e.target.closest("[data-order]");
    if(level)chosen.level=level.dataset.level;
    if(order)chosen.order=order.dataset.order;
    if(level||order)draw();
  });
  draw();
  // A request can outlast the poll interval. Keep the newest reply, including errors.
  let sent=0,received=0;
  const timer=setInterval(async()=>{
    if(!root.isConnected)return clearInterval(timer);
    if(document.hidden)return;
    const turn=++sent;
    const next=await api("health/sessions").catch(()=>null);
    if(turn<received)return;
    received=turn;
    failed=!next;
    if(failed){showWarning();return;}
    data=next;
    draw();
  },PERIOD);
  return root;
}
