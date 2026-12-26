import {serverNow} from "./clock.js";
import {formats,many,number,roundPercent,say,tr} from "./lang.js";
import {searchFor,age,api,esc,opt,when,notice} from "./ui.js";
import * as drafts from "./drafts.js";
import {providers,targets} from "./targets.js";
import {alsoCalled,other,toRead} from "./shown.js";

const controllers=targets.filter(t=>t.kind==="controller");
document.addEventListener("joined",({detail:t})=>{if(t.kind==="controller")controllers.push(t);});
const states=["Confirmed","On trial","To be confirmed","Exception","Archived"];
const sessions=new Map();
const routeFor=id=>id==="host"?"#chat":"#chat/"+id;

// Only status metadata is shared with the home page, never chat contents.
export function controllerStatus(id){
  const snapshot=sessions.get(id);
  if(!snapshot)return {state:"unknown"};
  const {checked,state,turnStartedAt}=snapshot;
  const age=serverNow()-checked;
  return {state:age>=-30000 && age<600000?state:"unknown",started:seconds(turnStartedAt),answerId:snapshot.answerId};
}
// The server names the controller's provider. Until it answers, use the configured seat.
const makers=Object.fromEntries(providers.map(p=>[p.maker,p.name]));
// A session that a project connects itself names its model in the table.
const guest=id=>targets.find(t=>t.id===id)?.ai;
export const agentFor=id=>sessions.get(id)?.agent||makers[guest(id)]||"Claude";
export const standingIn=id=>sessions.get(id)?.duty?.holder==="codex";
// How such a session is, in words. A reading that is too old counts as unknown. Undefined for every other chat.
export function linkFor(id){
  if(!guest(id))return undefined;
  const s=sessions.get(id),{state}=controllerStatus(id),now=serverNow()/1000,at=s?.linkAt??null;
  const silent=at===null||now-at>600||now-at< -30;
  const link=s?.link==="offline"?"offline":!s?.link||silent||!["idle","active"].includes(state)?"unknown":state==="active"?"busy":s.link;
  const word={idle:tr`Idle`,busy:tr`Busy`,offline:tr`Offline`,unknown:tr`Status unknown`}[link];
  return {link,word,there:["idle","busy"].includes(link),text:word+(at===null?"":" · "+age(at)+(link==="offline"?tr` still there`:""))};
}
const STATUS=["answerId","state","agent","link","turnStartedAt","newSince","binding"];
export function observeSession(id,data){
  const prev=sessions.get(id),prevLink=linkFor(id)?.link,now=serverNow();
  const fresh=prev && now-prev.checked>=-30000 && now-prev.checked<600000;
  let snapshot={...prev};
  if(data.binding && snapshot.binding && data.binding!==snapshot.binding)snapshot={};
  if(data.state==="offline")delete snapshot.contextStats;
  for(const key of ["answerId","agent","binding","createdAt","turnStartedAt","state","contextStats","link","linkAt","newSince","duty"]){
    if(Object.hasOwn(data,key))snapshot[key]=data[key];
  }
  if(data.state==="idle" || data.state==="offline")snapshot.turnStartedAt=null;
  snapshot.checked=now;
  sessions.set(id,snapshot);
  const changed=!fresh || STATUS.some(k=>snapshot[k]!==prev[k]) || linkFor(id)?.link!==prevLink || snapshot.duty?.holder!==prev.duty?.holder;
  if(changed)document.dispatchEvent(new Event("workstatus"));
  if(changed || snapshot.createdAt!==prev.createdAt || JSON.stringify(snapshot.contextStats)!==JSON.stringify(prev.contextStats))paintSessions();
}
function seconds(value){
  if(!Number.isFinite(value) || value<=0)return null;
  return value>1e11?value/1000:value;
}
function duration(stamp){
  if(!stamp)return tr`unknown`;
  const elapsed=serverNow()/1000-stamp;
  if(elapsed< -30)return tr`wrong time`;
  const n=Math.max(0,Math.floor(elapsed));
  if(n<60)return tr`${n} s`;
  return tr`${(n>=86400?tr`${Math.floor(n/86400)} ${many(Math.floor(n/86400),"day","days")}`+" ":"")+(n>=3600?tr`${Math.floor(n%86400/3600)} h`+" ":"")+Math.floor(n%3600/60)} min`;
}
const count=n=>Number.isSafeInteger(n) && n>=0?number.format(n):tr`unknown`;
function windowReading(stats){
  const {reportedWindow:w,reportedAt:at,lastInput:n,expectedWindow:expected,cached}=stats||{};
  const hasWindow=Number.isSafeInteger(w) && w>0;
  const elapsed=serverNow()/1000-at;
  const fresh=hasWindow && stats.currentReceipt!==false && !cached && Number.isFinite(at) && elapsed>=-30 && elapsed<=600;
  const mismatch=fresh && Number.isSafeInteger(expected) && w!==expected;
  const ratio=Number.isSafeInteger(n) && n>=0 && n<=w && hasWindow?
    tr` (${roundPercent(100*n/w,1)}%)`:"";
  const status=mismatch?tr`Differs from the plan`:!fresh?(hasWindow?tr`Last record, waiting for an update`:tr`Waiting for current data`):
    expected?tr`As planned`:tr`No plan to compare with yet`;
  const input=tr`Last read ${count(n)}${ratio}`;
  const stamp=Number.isFinite(at)?tr`recorded ${when(at)}`:"";
  const brief=hasWindow?(fresh?(tr`Context`+" "):(tr`Last known context`+" "))+count(w)+(mismatch?(" · "+tr`Differs from the plan`):""):tr`Context size not confirmed`;
  return {status,input,stamp,brief,mismatch,fresh};
}
function contextLabel(stats,reading){
  if(!stats)return tr`Waiting for the controller to connect`;
  const lines=[tr`Planned setting ${count(stats.targetWindow)}`+" · "+tr`about ${count(stats.expectedWindow)} readable`,
    tr`Compaction planned at ${count(stats.compactTarget)}`];
  if(stats.approvalCheck==="mismatch")lines.push(tr`Current permissions differ from the plan. Check the start settings first`);
  if(stats.approvalCheck==="workspace")lines.push(tr`Can only write in the workspace, with automatic review on`);
  if(stats.approvalCheck==="unknown")lines.push(tr`Current permissions not verified yet`);
  if(reading.mismatch)lines.push(tr`The context size of this turn differs from the plan. Check where the session was first opened`);
  if(reading.stamp)lines.push(reading.input+" · "+reading.stamp);
  if(stats.observed===0)lines.push(tr`No compaction seen yet`);
  else if(Number.isSafeInteger(stats.observed) && stats.observed>0){
    lines.push(tr`${stats.observed} ${many(stats.observed,"compaction","compactions")} seen`+(stats.at!=null?" · "+tr`latest ${when(stats.at)}`:""));
    if(stats.observed>=4)lines.push(tr`Compacted often enough to prepare a handover. It happens after you confirm`);
    const gap=stats.gapSeconds;
    if(Number.isSafeInteger(gap))lines.push(tr`The last two at the same context size were ${Math.floor(gap/60)} min ${gap%60} s apart`);
    if(Number.isSafeInteger(stats.before) || Number.isSafeInteger(stats.after))
      lines.push(tr`Read before and after the last compaction: ${count(stats.before)} → ${count(stats.after)}`);
  }
  return lines.join("\n");
}
// The facts nobody needs at a glance, for a tooltip.
export function sessionNote(id){
  const s=sessions.get(id);
  if(!s?.checked)return "";
  return [tr`Last checked ${formats.clock.format(s.checked)}${s.contextStats?" · "+windowReading(s.contextStats).brief:""}`,newSession(id)].filter(Boolean).join("\n");
}
// A new session in an old chat, for a day. The chat itself keeps a line where it began, see timeline.js.
export function newSession(id){
  const since=sessions.get(id)?.newSince,now=serverNow();
  if(!since||since>now+30000||now-since>=86400000)return "";
  const today=new Date(since).toDateString()===new Date(now).toDateString();
  return tr`New session since ${(today?formats.time:formats.day).format(since)}`;
}
export function paintSessions(){
  for(const el of document.querySelectorAll("[data-context]")){
    const s=sessions.get(el.dataset.context)||{};
    const age=serverNow()-s.checked;
    const valid=age>=-30000 && age<=600000 && s.state!=="offline";
    const stats=valid?s.contextStats:null;
    const reading=windowReading(stats);
    el.dataset.windowState=reading.mismatch?"mismatch":reading.fresh?"live":"unknown";
    if(!el.classList.contains("rule-session")){
      el.textContent=reading.brief+(el.classList.contains("usage-context") && reading.stamp?
        " · "+reading.input+" · "+reading.stamp:"");
      el.title=[reading.input,reading.stamp,tr`See how much can be read at once`].filter(Boolean).join(" · ");
      continue;
    }
    const created=seconds(s.createdAt),turn=seconds(s.turnStartedAt),ageEl=el.querySelector("small");
    el.querySelector("b").textContent=valid?(s.state==="idle"?tr`Idle`:s.state==="active"?tr`This turn ${duration(turn)}`:tr`unknown`):tr`Not connected`;
    ageEl.hidden=valid && !created;
    ageEl.textContent=valid?(created?tr`Session length: ${duration(created)}`:""):tr`Waiting for a reliable time`;
    el.querySelector(".window-size").textContent=count(stats?.reportedWindow);
    el.querySelector(".window-state").textContent=reading.status;
    el.querySelector(".context-stats").textContent=contextLabel(stats,reading);
    el.title=valid?[created&&tr`created ${when(created)}`,tr`last checked ${when(s.checked/1000)}`].filter(Boolean).join(" · "):"";
  }
}
setInterval(()=>{if(!document.hidden)paintSessions();},5000);

const labels={scope:tr`Scope`,mode:tr`Mode`,provider:tr`Provider / tool`,effort:tr`Starting effort`,context:tr`Context scope`};
const efforts={low:tr`Low`,medium:tr`Medium`,high:tr`High`,xhigh:tr`Very high`,max:tr`Max`};
// Title, mode, effort, context, text. The server knows the three in the middle by these names.
const starter=[
  [tr`Bulk checks`,"Checked by script","Default","Smallest excerpt",tr`When input and output are clear and the check can be repeated, prefer a script with a fixed result.`],
  [tr`Regular work`,"Regular work","medium","Related files and tests",tr`Everyday development with a clear scope. Check the acceptance criteria first, then adjust to the difficulty.`],
  [tr`Hard debugging`,"Hard debugging","high","Evidence across modules",tr`For faults across modules, failures that are hard to repeat, or higher risk. Provide a failing example, the dependencies and a way back.`],
  [tr`Final check of a major version`,"Final acceptance","xhigh","Material for an independent review",tr`Only for clear blockers or the final check of a major version. Record the evidence for the risk and keep the review independent.`]
];
function tags(profile){
  if(!profile)return "";
  const values=profile.mode==="Checked by script"?[profile.scope,profile.mode,profile.context]:
    [profile.scope,profile.mode,profile.provider,profile.model,efforts[profile.effort]||profile.effort,profile.context];
  return '<div class="profile-tags">'+values.filter(Boolean).map(v=>'<span class="pill">'+esc(say(v))+'</span>').join("")+'</div>'+
    (profile.stop?"<small>"+tr`When to stop or lower the effort`+" · "+toRead(profile.stop,"host")+"</small>":"");
}
function formProfile(form,item,profiles){
  if(!profiles){form.querySelector(".rule-profile").hidden=true;return {refresh(){},read(){}};}
  const slot=form.querySelector(".rule-profile");
  const enabled=slot.querySelector("input");
  const fields=slot.querySelector("fieldset");
  const options={};
  for(const [key,title] of Object.entries(labels)){
    const label=document.createElement("label"), select=document.createElement("select");
    select.dataset.field=key;
    select.name="profile."+key;
    label.append(title,select);
    for(const value of profiles[key])select.add(new Option(key==="effort"?efforts[value]||say(value):say(value),value));
    if(item?.profile?.[key])select.value=item.profile[key];
    options[key]=select;
    fields.append(label);
  }
  const model=document.createElement("input"), stop=document.createElement("input");
  for(const [field,title,key,max] of [[model,tr`Model name (optional)`,"model",64],[stop,tr`When to stop or lower the effort`,"stop",350]]){
    const label=document.createElement("label");
    label.append(title,field);
    field.dataset.field=key;
    field.name="profile."+key;
    field.value=item?.profile?.[key]||"";
    field.maxLength=max;
    fields.append(label);
  }
  model.placeholder=tr`e.g. Gemini Neon. Empty: the controller chooses`;
  stop.placeholder=tr`e.g. back to normal once the named check passes`;
  function refresh(){
    fields.hidden=!enabled.checked;
    fields.disabled=!enabled.checked;
    const script=options.mode.value==="Checked by script";
    options.provider.disabled=options.effort.disabled=model.disabled=script;
    stop.required=!script && ["xhigh","max"].includes(options.effort.value);
    stop.parentElement.firstChild.textContent=stop.required?tr`When to stop or lower the effort (required)`:tr`When to stop or lower the effort`;
  }
  enabled.checked=!!item?.profile;
  enabled.onchange=options.mode.onchange=options.effort.onchange=refresh;
  refresh();
  return {refresh,read(){
    if(!enabled.checked)return null;
    const profile=Object.fromEntries(Object.entries(options).map(([k,v])=>[k,v.value]));
    const script=profile.mode==="Checked by script";
    if(script){profile.provider="Controller’s choice";profile.effort="Default";}
    return {...profile,model:script?"":model.value.trim(),stop:stop.value.trim()};
  }};
}
function studioReference(root,data,edit){
  const area=root.querySelector(".routing");
  if(!data.profiles){area.hidden=true;return;}
  area.innerHTML=`<div class="section-head"><h2>${tr`Assignment settings`}</h2><a href="#accounts">${tr`See AI accounts ↗`}</a></div>
    <p>${tr`Pick a type of task to start a rule from, then set the scope, provider, model, effort and context. The controller checks the recommendation and uses it for new tasks.`}</p>
    <div class="toolbar"></div>
    <div class="grid studio-rules"></div>`;
  for(const [title,mode,effort,context,body] of starter){
    const btn=document.createElement("button");
    btn.textContent=title+" · "+(mode==="Checked by script"?tr`script`:efforts[effort]||say(effort));
    btn.onclick=()=>edit({title,body,category:tr`Assignment`,status:"On trial",source:tr`Server Hub`+" · "+tr`assignment template`,
      profile:{scope:"All projects",mode,effort,context,provider:"Controller’s choice"}});
    area.querySelector(".toolbar").append(btn);
  }
  for(const studio of data.studios||[]){
    const card=document.createElement("article");
    card.className="card";
    const link=studio.url?'<a target="_blank" rel="noopener noreferrer" href="'+esc(studio.url)+'">'+tr`Project rules ↗`+"</a>":"";
    card.innerHTML=('<div class="row"><h3>'+esc(studio.name)+"</h3>"+link+"</div><small>"+tr`Project’s own text`+" · "+tr`read only`+"</small>");
    if(!studio.rules.length)card.append(" "+tr`The project rules cannot be read right now`);
    for(const rule of studio.rules){
      const details=document.createElement("details");
      details.open=rule.id==="tiers";
      details.innerHTML=("<summary>"+toRead(rule.title,studio.key)+"</summary><small>"+esc(say(rule.scope))+" · "+esc(say(rule.status))+" · "+esc(rule.date)+"</small><p>"+toRead(rule.body,studio.key)+'</p><button type="button">'+tr`Start a rule from this`+"</button>");
      details.querySelector("button").onclick=()=>edit({category:tr`Assignment`,title:rule.title,body:rule.body,status:"To be confirmed",
        source:studio.name+" · "+rule.id+" · "+rule.date,profile:{scope:studio.name}});
      card.append(details);
    }
    area.querySelector(".studio-rules").append(card);
  }
}

function editor(item,reload,profiles,toast,root){
  const dialog=document.createElement("dialog");
  dialog.className="rule-editor";
  dialog.innerHTML=`<form class="stack">
    <h2>${item?.id?tr`Edit rule`:tr`New general rule`}</h2>
    <small role="status"></small>
    <label>${tr`Name of the rule`}<input name="title" required maxlength="140"></label>
    <div class="form-grid"><label>${tr`Category`}<input name="category" required maxlength="40" placeholder="${tr`e.g. handover`}"></label>
    <label>${tr`Status`}<select name="status">${states.map(s=>opt(s,say(s))).join("")}</select></label></div>
    <div class="rule-profile">
      <label class="attach-profile"><input type="checkbox" name="profile">${tr`Set how work is assigned`}</label>
      <fieldset class="form-grid" hidden></fieldset>
    </div>
    <label>${tr`When it applies and what to do`}<textarea name="body" rows="5" maxlength="6000" required></textarea></label>
    <label>${tr`Source`}<input name="source" required maxlength="300" placeholder="${tr`Meeting, document or decision of the owner`}"></label>
    <label>${tr`Reason for this change`}<input name="note" required maxlength="500"></label>
    <small>${tr`The effort is a recommendation and depends on what the model supports. Saving creates a new version. It does not change the project’s text, running tasks, models or permissions.`}</small>
    ${item?.id?`<input type="hidden" name="version" value="${Number(item.version)}">`:""}<div role="alert"></div>
    <div class="row"><button type="button">${tr`Cancel`}</button><button class="primary">${tr`Save version`}</button></div>
  </form>`;
  const form=dialog.querySelector("form");
  for(const key of ["title","category","body","source","status"])form.elements[key].value=item?.[key]??(key==="status"?"On trial":"");
  const profile=formProfile(form,item,profiles);
  // The Escape key and a reload keep what was written. Cancel throws it away.
  const place="rule/"+(item?.id||item?.source||"new");
  const kept=drafts.formDraft(form,place),version=form.elements.version;
  profile.refresh();
  if(kept.found)form.querySelector("[role=status]").textContent=version&&Number(version.value)!==item.version?
    tr`What you had not saved is back. The rule has a newer version since then, so compare before you save. “Cancel” throws your words away.`:tr`What you had not saved is back. “Cancel” throws it away.`;
  dialog.onclose=()=>dialog.remove();
  form.querySelector("button").onclick=()=>{
    const before=drafts.read(place);
    kept.sent();dialog.close();
    if(before)toast?.(tr`Discarded.`,()=>{
      if(drafts.read(place))return;
      drafts.write(place,before);
      if(root.isConnected)editor(item,reload,profiles,toast,root);
    });
  };
  form.onsubmit=async e=>{
    e.preventDefault();
    const submit=form.querySelector(".primary");
    const key=item?.id?null:kept.creationKey(),sent=kept.snapshot();
    submit.disabled=form.inert=true;
    const data=Object.fromEntries([...new FormData(form)].filter(([name])=>!name.startsWith("profile")));
    data.profile=profile.read();
    if(item?.id)data.version=item.version;else data.key=key;
    try{
      await api(item?.id?"rules/"+item.id:"rules",item?.id?"PATCH":"POST",data);
      // Escape can leave a newer draft in another dialog while this save is on the way.
      if(kept.snapshot()===sent)kept.sent();
      dialog.close();
      await reload();
    }catch(err){
      form.querySelector('[role="alert"]').textContent=err.message;
      submit.disabled=form.inert=false;
    }
  };
  document.body.append(dialog);
  dialog.showModal();
}

const sourceLabel=source=>source;
export function rulesPage(data,reload,toast){
  const edit=item=>editor(item,reload,data.profiles,toast,root);
  const root=document.createElement("div");
  root.className="rules-page";
  root.innerHTML=`<section><div class="section-head"><p>${tr`Working agreements shared by all projects. Exceptions and special requirements stay in the workbench of each project.`}</p><button class="primary">${tr`+ New rule`}</button></div>
    <div class="toolbar"><input type="search" placeholder="${tr`Search titles, text or sources`}" aria-label="${tr`Search rules`}">
    <select aria-label="${tr`Filter rules`}"><option>${tr`Current rules`}</option>${states.map(s=>opt(s,say(s))).join("")}</select>
    ${data.guide?`<a href="${esc(data.guide)}" target="_blank" rel="noopener noreferrer">${tr`Assignment and handover guide ↗`}</a>`:""}
    ${data.review?`<a href="${esc(data.review)}" target="_blank" rel="noopener noreferrer">${tr`Token saving guide ↗`}</a>`:""}</div>
    <div class="stack rule-list"></div>
  </section>
  <section class="routing"></section>
  <section id="controller-context">
    <div class="section-head"><h2>${tr`How much each controller can read at once`}</h2><small>${tr`In tokens`} · ${tr`click to open the chat`}</small></div>
    <div class="grid">${controllers.map(({id,name})=>
      '<a class="card rule-session" data-target="'+id+'" data-context="'+id+'" href="'+routeFor(id)+'"><span>'+name+" ↗</span><b>"+tr`Checking…`+'</b><small></small><div class="window-report">'+tr`Context size reported by the AI`+'<strong class="window-size"></strong><span class="window-state"></span></div><small class="context-stats"></small></a>').join("")}</div>
    <p class="meta">${tr`The context size is how much can be read at once. The percentage only covers what was read last. How much is left right now is not known.`}</p>
    <p class="meta">${tr`After a reconnect, or when data is older than 10 minutes, the last record is shown. The length of a chat includes waiting time and says nothing about cost.`}</p>
    <p class="meta">${tr`When a chat gets too long, the AI compacts older content into a summary. This only shows what was seen while the Hub was connected, up to 128 in the last 32 days. Some may be missing.`}</p>
  </section>`;
  const search=root.querySelector('input[type=search]'),filter=root.querySelector('select');
  studioReference(root,data,edit);
  const list=root.querySelector(".rule-list");
  function draw(){
    list.replaceChildren();
    const matches=searchFor(search.value);
    for(const item of data.items){
      if(filter.selectedIndex?item.status!==filter.value:item.status==="Archived")continue;
      if(!matches([item.title,item.category,item.source,sourceLabel(item.source),item.body,alsoCalled(item.title,"host"),alsoCalled(item.body,"host"),...Object.values(item.profile||{}),efforts[item.profile?.effort]]))continue;
      const card=document.createElement("article");
      card.className="card rule-entry";
      const own={item:"rule/"+item.id},title=toRead(item.title,"host",own),body=toRead(item.body,"host",own);
      card.innerHTML=`<div class="row"><small>${esc(item.category)} · ${tr`version ${item.version}`}</small>
        ${other(own.item)}<span class="pill" data-status="${esc(item.status)}">${esc(say(item.status))}</span></div>
        <h3>${title}</h3>${tags(item.profile)}<p>${body}</p>
        <div class="row"><small>${tr`Source`} · ${tr`${esc(sourceLabel(item.source))} · updated ${when(item.updated)}`}</small>
        <div><button>${tr`Earlier versions`}</button> <button>${tr`Edit`}</button></div></div>
        <div class="rule-history" hidden></div>`;
      const [history,revise]=card.querySelectorAll("button:not(.other)");
      revise.onclick=()=>edit(item);
      history.onclick=async()=>{
        const block=card.querySelector(".rule-history");
        if(!block.hidden){block.hidden=true;history.textContent=tr`Earlier versions`;return;}
        try{
          const result=await api("rules/"+item.id);
          block.innerHTML=result.history.map(v=>"<div><b>"+tr`version ${v.version}`+" · "+esc(say(v.status))+" · "+toRead(v.title,"host")+"</b>"+tags(v.profile)+"<p>"+toRead(v.body,"host")+"</p><small>"+when(v.updated)+" · "+esc(sourceLabel(v.source))+" · "+(v.note==="First entry"?esc(say(v.note)):toRead(v.note,"host"))+"</small></div>").join("");
          block.hidden=false;
          history.textContent=tr`Hide history`;
        }catch(e){notice(e.message);}
      };
      list.append(card);
    }
    if(!list.children.length)list.textContent=tr`No rules match.`;
  }
  search.oninput=draw;
  filter.onchange=draw;
  root.querySelector(".primary").onclick=()=>edit(null);
  draw();
  requestAnimationFrame(paintSessions);
  return root;
}
