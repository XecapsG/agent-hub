// Usage: what is left of each account, and per channel which project used how much and when. usage-sums.js does the
// arithmetic. The limits an account reports, the Token and the estimates between them stay apart.
import {serverNow} from "./clock.js";
import {lower,many,number,roundPercent,say,tr} from "./lang.js";
import {api,esc,holds,isOld,opt,stale as old,when,source,empty,table} from "./ui.js";
import {paintSessions} from "./rules.js";
import {targets} from "./targets.js";
import {fillOf} from "./load.js";
import {brief,clock,countsOld,day,forecast,FORECAST_AGE,gaps,lead,makers,mark,midnight,percent,period,ranges,short,span,story,ticks,today} from "./usage-sums.js";

const exact=n=>number.format(n);
const state={period:"24h",open:new Set()};
const explanations={
  codex:tr`Running totals of the Codex sessions on this server, with sub-sessions and archived ones. Assigned by working folder. They can include context read again, cache and what sessions took over from others.`,
  claude:tr`Only numbers, model, time and project folder are taken from the session records, never the text. Each answer counts once, and helpers count for the project of the session that sent them. The running controller sessions report the quota percentages.`,
  gemini:tr`Antigravity reports quota per account and model group. Usage per project can be entered by hand. The Claude / GPT group here is not a Claude Code or Codex subscription.`,
  grok:tr`Usage numbers of every Grok Build turn, assigned by working folder. Work in temporary folders has no project. Records of the earlier Grok access are included.`,
  // What is paid by use belongs to one project. config/hub.json says which and how it is counted.
  deepseek:tr`Records of pay-as-you-go use, input plus output.`,
  openai:tr`Records of the OpenAI API, separate from Codex.`
};

const GROK=tr`Grok server CLI quota. Web quota may differ.`;
const GROK_BUTTON='<button type="button" class="grok-reading">'+tr`Enter a reading`+"</button>";

// How the rest of the week looks: at the speed seen last, or against the share of the week that has passed.
function pace(w,now,account){
  if(w.minutes!==10080 || !w.reset)return "";
  if(w.used>=100)return '<small class="pace current">'+tr`Used up, waiting for the reset`+"</small>";
  const f=forecast(account,now);
  if(!w.family && f?.short)return '<small class="pace current">'+tr`At the speed of the last ${span(f.seen)}, it runs out in about ${span(f.lasts)}`+"</small>";
  const passed=100-(w.reset-now)/6048;
  if(!(passed>=0 && passed<=100))return "";
  const gap=w.used-passed;
  return '<small class="pace current">'+tr`${roundPercent(passed)}% of the week has passed. ${gap>8?tr`Going fast, hand out less work`:gap<-8?tr`Going slowly, room for more work`:tr`On pace`}`+"</small>";
}
function wishText(g,now){
  const target=tr`By ${when(g.deadline)}, leave ${g.reserve}%`;
  if(!(g.until>now))return target+" · "+tr`Waiting for a fresh reading`;
  const n=x=>x==null?"—":Number(x.toFixed(1));
  const line=g.status==="done"?tr`Reserve reached`:g.status==="waiting"?tr`Waiting for 3 hours of readings`:
    g.status==="slow"?tr`Too slow. ${n(g.points3/3)} an hour, need ${n(g.needed)}`:
    g.status==="fast"?(g.empty?tr`Too fast. Empty at ${when(g.empty)}`:tr`Too fast. Reserve reached at ${when(g.reach)}`):tr`On pace`;
  return target+"<br>"+tr`Used ${n(g.points3)} / ${n(g.points24)} points in 3 / 24 hours`+"<br>"+
    (g.status==="slow"?"":tr`Need ${n(g.needed)} points an hour`+" · ")+line;
}

// First on the page: what speaking to the AIs costs before they have read a word.
function prompts(q){
  if(!q)return "";
  const row=(name,part)=>[name,exact(part("day").calls),exact(part("day").tokens),exact(part("week").tokens),exact(part("all").tokens)];
  const kinds=[row(tr`Chinese to English`,w=>q[w].english),row(tr`Polishing spoken English`,w=>q[w].polish),row(tr`Shown in Chinese on the page`,w=>q[w].shown)].filter(r=>r[4]!=="0");
  const cents=n=>n>0&&n<.0001?tr`less than $0.0001`:"$"+n.toFixed(4);
  return `<section class="prompt-use"><div class="section-head"><h2>${tr`Between Chinese and English`}</h2><small>${tr`Counted since ${when(q.since)}`}</small></div>
    <article class="card quota" data-tone="ok"><div class="row"><b>${exact(q.day.tokens)}</b><span>${tr`tokens in the last 24 hours`}</span><span class="push">${tr`about ${cents(q.day.dollars)}, last 7 days about ${cents(q.week.dollars)}`}</span></div>
    <details><summary>${tr`Translation details`}</summary>
    ${table([tr`What`,tr`Times, last 24 hours`,tr`Tokens, last 24 hours`,tr`Last 7 days`,tr`All`],kinds,"")}
    <small>${tr`Each prompt carries about 700 tokens of instructions, which DeepSeek mostly reads from its cache at a much lower price. `}${q.all.claude?tr`Claude used ${exact(q.all.claude)} ${many(exact(q.all.claude),"token","tokens")} at no extra cost under your subscription.`:""}</small></details></article></section>`;
}
const quotaLeft=used=>Number(roundPercent(100-used,1));
function resetText(w,plan,now){
  if(!w.reset)return tr`reset time unknown`;
  const end=plan?.earlyReset??w.reset,seconds=end-now,drop=plan?.drop;
  const left=seconds<3600?tr`${Math.ceil(seconds/60)} min`:span(seconds);
  const next=seconds>0?tr`resets in ${left}`:tr`Waiting for usage to fall`;
  const exact=plan?.earlyReset?tr`Expected early at ${when(end)}, provider shows ${when(w.reset)}`:when(end);
  return '<span class="current">'+next+" · "+exact+'</span><span class="stale">'+
    (plan?.earlyReset?exact:tr`resets ${when(end)}`)+"</span>"+
    (w.pending?"<br>"+tr`Readings disagree. Waiting for confirmation.`:"")+
    (drop?"<br>"+tr`Usage fell early at ${when(drop.at)} from ${drop.before}% to ${drop.after}%`:"");
}
function hourlyText(plan,now){
  if(!plan)return "";
  const fresh=plan.until>now,points=fresh?plan.hourPoints:null,count=fresh&&plan.reset>now?plan.helpers:null;
  const used=points==null?tr`Last hour’s usage unknown`:tr`Used ${points} percentage ${many(points,"point","points")} in the last hour`;
  const helpers=count===0?tr`Stop reached. No new helpers`:count==null?tr`Helper count unknown`:
    tr`At this rate, about ${count} ${many(count,"helper","helpers")} in total to reach ${plan.stop}% by reset`;
  const expected=plan.reset>now&&"projectedLeft" in plan?"<br>"+(fresh&&plan.projectedLeft!=null?
    tr`At today’s pace (${plan.todayRate} ${many(plan.todayRate,"point","points")} per hour), about ${plan.projectedLeft}% left at reset`:tr`Forecast unavailable`):"";
  return '<small>'+used+"<br>"+helpers+expected+"</small>";
}
const money=b=>[b,...b.others||[]].map(m=>esc(m.sign)+m.total.toFixed(2)).join(" + ");
function summary(data){
  const note=text=>text?" <small>"+esc(text)+"</small>":"";
  const rows=makers.filter(k=>!data.hide?.includes(k)).map(k=>{
    const key=k==="grok"?"grok-xai":k,account=data.limits[key],now=data.now;
    const active=(account?.windows||[]).filter(w=>(!w.reset||w.reset>now)&&(k!=="gemini"||w.family==="gemini"));
    const current=w=>w.until>now&&(w.observedAt??account.at)<=now+30;
    // Keep a confirmed stop visible until reset. Never add independent limits.
    const live=active.filter(w=>current(w)||w.used===100&&w.reset);
    const w=(live.length?live:active).sort((a,b)=>b.used-a.used)[0];
    const c=today(data,k),top=c?.projects[0];
    const status=c?.stopped?tr`old reading`:data.sources[k]?.manual?tr`by hand`:c?.incomplete||c?.late?tr`reading incomplete`:"";
    const most=top?.value?esc(top.title)+" · "+exact(top.value)+note(status):"—";
    const b=k==="deepseek"&&data.balance,paid=k==="deepseek"||k==="openai";
    const name=esc(say(data.accounts[key]||short[k]))+note(w&&say(w.label))+note(account?.manual?tr`by hand`:"");
    const used=w?w.used+"%":paid&&c?.value?tr`${exact(c.value)} tokens today`:"—";
    const left=w?quotaLeft(w.used)+"%":b?money(b):"—";
    const stale=w?!current(w):b&&(b.old||b.until<=now);
    return [name+note(stale?tr`old reading`:""),used,left,w?.reset?when(w.reset):"—",most];
  });
  return rows.length?`<div class="section-head"><h2>${tr`Accounts at a glance`}</h2><small>${tr`The tightest active limit is shown. Today starts at local midnight. Rankings exclude cache reads where tracked.`}</small></div>`+
    table([tr`Account`,tr`Used`,tr`Left`,tr`Renews`,tr`Top project today (tokens)`],rows,""):"";
}
function readings(data){
  const html=[],hidden=key=>data.hide?.includes(key==="grok-xai"?"grok":key);
  if(!data.limits["grok-xai"]&&!hidden("grok"))html.push('<article class="card quota" data-tone="old"><div class="row"><h3>'+esc(say(data.accounts["grok-xai"]))+'</h3></div><div class="row"><b>—</b></div><small>'+tr`No reading yet`+"</small><small>"+GROK+"</small>"+GROK_BUTTON+"</article>");
  for(const [key,account] of Object.entries(data.limits)){
    if(hidden(key))continue;
    const wish=account.wish?.deadline>data.now?account.wish:null;
    const chosen=account.windows.find(row=>"editUntil" in row)??account.windows[0];
    for(const w of account.windows){
      const over=w.reset && w.reset<=data.now;
      if(over){
        html.push('<article class="card quota" data-tone="old"><div class="row"><h3>'+esc(say(data.accounts[key]||key))+'</h3><span class="meta">'+esc(say(w.label))+'</span></div><div class="row"><b>—</b></div><small>'+tr`past its reset time, no new reading yet`+"</small>"+(key==="grok-xai"?"<small>"+GROK+"</small>"+GROK_BUTTON:"")+"</article>");
        continue;
      }
      const plan=chosen===w?account.pace:null;
      const goal=wish&&chosen===w?'<small class="pace">'+wishText(wish,data.now)+"</small>":plan?.earlyReset||plan?.helpers===0?"":pace(w,data.now,account);
      const edit=w.editUntil>data.now?'<button type="button" data-reset="'+esc(key)+'">'+tr`Set earlier reset`+"</button>"+
        (plan?.earlyReset&&plan.earlyReset<=data.now?"":'<button type="button" data-wish="'+esc(key)+'">'+tr`Set quota target`+"</button>"):"";
      const stale=isOld(w);
      const tone=stale?"old":w.used>=90?"high":w.used>=70?"medium":"ok";
      const name=say(data.accounts[key]||key);
      const estimated=w.estimated&&!stale&&!countsOld(data.sources[key==="grok-xai"?"grok":key],data.now)?Object.entries(w.estimated).sort((a,b)=>b[1]-a[1]):[];
      const approx=estimated.length?"<details><summary>"+tr`Estimated quota used by project`+"</summary><small>"+tr`Since ${when(w.baseAt)} the account has used ${(w.used-w.baseUsed).toFixed(2)} more percentage points. They are shared out by the tokens of each project in that time. Differences between models, other devices and a change of account are not counted.`+"</small>"+estimated.map(([k,v])=>"<p>"+tr`${esc(k)} about ${v>0&&v<.01?tr`under 0.01`:v.toFixed(2)} percentage ${many(v>0&&v<.01?tr`under 0.01`:v.toFixed(2),"point","points")}`+"</p>").join("")+"</details>":"";
      html.push('<article class="card quota" data-tone="'+tone+'" '+holds(w)+'><div class="row"><h3>'+esc(name)+'</h3><span class="meta">'+esc(say(w.label))+'</span></div><div class="row"><b>'+quotaLeft(w.used)+"%</b><span>"+tr`left`+old()+'</span><span class="push">'+tr`${w.used}% used`+'</span></div><progress aria-label="'+tr`Quota left`+'" max="100" value="'+(100-w.used)+'"></progress><small>'+resetText(w,plan,data.now)+"</small>"+hourlyText(plan,data.now)+goal+weeklyShares(data,key,w,edit)+(account.manual?("<small>"+tr`Entered by hand. The program cannot read it`+"</small>"):"")+source(w.observedAt??account.at)+(key==="grok-xai"?'<small>'+GROK+'</small>'+(account.manual||stale?GROK_BUTTON:""):"")+approx+"</article>");
    }
  }
  const b=data.balance;
  if(!hidden("deepseek"))html.push('<article class="card quota" data-tone="'+(isOld(b)?"old":"ok")+'"'+(b?" "+holds(b):"")+'><div class="row"><h3>'+esc(data.accounts.deepseek)+'</h3><span class="meta">'+tr`Pay as you go`+'</span></div><div class="row"><b>'+(b?money(b):"—")+"</b>"+(b?'<span>'+tr`balance`+old()+'</span>':"")+"</div>"+(b?source(b.at):("<small>"+tr`balance not connected yet`+"</small>"))+"</article>");
  return '<div class="section-head"><h2>'+tr`Account quota`+"</h2><small>"+tr`From the providers`+" · "+tr`per account`+"</small></div>"+(html.length?'<div class="grid quota-grid">'+html.join("")+'</div><small>'+tr`Helper estimates use account usage and helper hours. Missing data shows as unknown. Limits apply.`+"</small>":empty(tr`No account quota that can be verified`));
}

function weeklyShares(data,key,w,edit){
  if(!w.shares||!data.projects?.length)return edit;
  const current=data.now<w.until&&!countsOld(data.sources[key==="grok-xai"?"grok":key],data.now);
  const rows=Object.entries(w.shares).map(([project,limit])=>{
    const space=data.spaces?.[project],name=esc(space?.title||project);
    const used=current?w.points?.[project]:null;
    const label=used==null?tr`${name} has ${limit} ${many(limit,"point","points")}`:used>limit?
      tr`${name} used about ${used} ${many(used,"point","points")}, over its share of ${limit}.`:tr`${name} used about ${used} of ${limit} ${many(limit,"point","points")}`;
    return `<small>${label}</small><span class="use-track weekly-track" aria-hidden="true">${used?bar(used/100,space?.id||""):""}<i class="share-mark" data-mark="${limit}"></i></span>`;
  });
  return `<div class="wrap">${edit}<button type="button" class="share-edit" data-key="${esc(key)}" data-end="${w.reset}">${tr`Set weekly share`}</button></div>`+
    (rows.length?`<small>${tr`Estimated from tokens. The full week is 100 points.`}</small>`+rows.join(""):"");
}

function wishForm(key,account,refresh,early=false){
  const w=account.windows.find(row=>row.editUntil),g=account.wish?.deadline>serverNow()/1000?account.wish:null;
  const local=d=>new Date(d.getTime()-d.getTimezoneOffset()*60000).toISOString().slice(0,16);
  const previous=account.pace?.earlyReset??null,limit=early?w.reset-1:previous??w.reset;
  const dialog=document.createElement("dialog");
  dialog.className="rule-editor";
  dialog.innerHTML=`<form class="stack"><h2>${early?tr`Set earlier reset`:tr`Set quota target`}</h2>
    ${early?`<small>${tr`The provider shows ${when(w.reset)}. The earlier time is for planning. It clears after a confirmed drop. Leave blank to remove it.`}</small>`:""}
    <label>${tr`Use by (local time)`}<input name="deadline" type="datetime-local" ${early&&previous?"":"required"} max="${local(new Date(limit*1000))}"></label>
    ${early?"":`<label>${tr`Reserve (%)`}<input name="reserve" type="number" required min="0" max="100" value="${g?.reserve??10}"></label>`}
    <div role="alert"></div><div class="row"><button type="button">${tr`Cancel`}</button><button class="primary">${early?tr`Save time`:tr`Save target`}</button></div></form>`;
  const form=dialog.querySelector("form"),{deadline,reserve}=form.elements;
  const initial=early?previous:g?.deadline;
  if(initial)deadline.value=local(new Date(initial*1000));
  quotaDialog(dialog,form,refresh,()=>{
    const date=new Date(deadline.value);
    if((deadline.value||!early||!previous)&&(!Number.isFinite(date.getTime())||local(date)!==deadline.value))throw Error(tr`Invalid local time. Nothing saved. Choose the time again.`);
    if(early)return {earlyReset:key,time:deadline.value?date.getTime()/1000:null,reset:w.reset,at:w.observedAt??account.at,seen:previous};
    return {useBy:key,deadline:date.getTime()/1000,reserve:Number(reserve.value),reset:w.reset,seen:w.seen};
  });
}

function shareForm(data,button,refresh){
  const provider=button.dataset.key,reset=Number(button.dataset.end);
  const {shares}=data.limits[provider].windows.find(w=>w.shares&&w.reset===reset);
  const dialog=document.createElement("dialog");
  dialog.className="rule-editor";
  dialog.innerHTML=`<form class="stack"><h2>${esc(say(data.accounts[provider]))} · ${tr`Set weekly share`}</h2>
    <label>${tr`Project`}<select name="project">${data.projects.map(p=>opt(p,data.spaces?.[p]?.title||p)).join("")}</select></label>
    <label>${tr`Points (0 to 100, leave blank to clear)`}<input name="points" type="number" min="0" max="100"></label>
    <div role="alert"></div><div class="row"><button type="button">${tr`Cancel`}</button><button class="primary">${tr`Save share`}</button></div></form>`;
  const form=dialog.querySelector("form"),{project,points}=form.elements;
  const previous=()=>Object.hasOwn(shares,project.value)?shares[project.value]:null;
  project.onchange=()=>{points.value=previous()??"";};
  project.onchange();
  quotaDialog(dialog,form,refresh,()=>({provider,reset,project:project.value,previous:previous(),share:points.value===""?null:Number(points.value)}));
}

function quotaDialog(dialog,form,refresh,body){
  dialog.onclose=()=>dialog.remove();
  form.querySelector("button").onclick=()=>dialog.close();
  form.onsubmit=async e=>{
    e.preventDefault();
    const save=form.querySelector(".primary");
    save.disabled=true;
    try{
      await api("usage","POST",body());
      dialog.close();await refresh();
    }catch(error){form.querySelector('[role="alert"]').textContent=error.message;save.disabled=false;}
  };
  document.body.append(dialog);
  dialog.showModal();
}

function grokForm(refresh){
  const dialog=document.createElement("dialog");
  dialog.className="rule-editor";
  dialog.innerHTML=`<form class="stack"><h2>${tr`Enter the quota of Grok Build`}</h2>
    <small>${tr`Open grok-xai on the server, type /usage and enter the two numbers you see. It shows how much is used, here you enter how much is left. If it is used up, enter 0. The reset time is in UTC.`}</small>
    <label>${tr`Percent left`}<input name="left" type="number" required min="0" max="100" step="any"></label>
    <label>${tr`Reset time (UTC)`}<input name="reset" type="datetime-local" required></label>
    <output></output>
    <div role="alert"></div><div class="row"><button type="button">${tr`Cancel`}</button><button class="primary">${tr`Save reading`}</button></div></form>`;
  const form=dialog.querySelector("form");
  dialog.onclose=()=>dialog.remove();
  form.querySelector("button").onclick=()=>dialog.close();
  const {left}=form.elements;
  // The saved reading has two decimals of use, then the card and bar round in turn.
  const preview=()=>roundPercent(quotaLeft(Number(roundPercent(100-Number(left.value),2))));
  left.oninput=()=>{form.querySelector("output").textContent=left.value&&left.validity.valid?tr`After saving, the top bar shows Grok ${preview()}%`:"";};
  form.onsubmit=async e=>{
    e.preventDefault();
    const button=form.querySelector(".primary");
    button.disabled=true;
    try{
      await api("usage","POST",{account:"grok-xai",used:100-Number(left.value),reset:Math.round(Date.parse(form.elements.reset.value+"Z")/1000)});
      dialog.close();await refresh();
    }catch(e){form.querySelector('[role="alert"]').textContent=e.message;button.disabled=false;}
  };
  document.body.append(dialog);
  dialog.showModal();
}

// Channels without automatic numbers per project.
const byHand=data=>["claude","gemini"].filter(k=>!data.sources[k]||data.sources[k].manual);

function manualForm(data,refresh){
  const dialog=document.createElement("dialog");
  dialog.className="rule-editor";
  dialog.innerHTML=`<form class="stack"><h2>${tr`Enter total usage`}</h2>
    <small>${tr`Only for channels without automatic records. Enter the project’s total tokens so far. The first entry only sets the starting point. After that, the increase between two entries counts at the time of the entry.`}</small>
    <label>${tr`Project`}<select name="project">${data.projects.filter(p=>p!=="No project").map(p=>opt(p,p,p===data.payer)).join("")}</select></label>
    <label>${tr`Channel`}<select name="provider">${byHand(data).map(k=>opt(k,data.providers[k])).join("")}</select></label>
    <small id="prev"></small><label>${tr`Total tokens now`}<input name="total" type="number" required min="0" max="1000000000000000" step="1"></label>
    <div role="alert"></div><div class="row"><button type="button">${tr`Cancel`}</button><button class="primary">${tr`Save reading`}</button></div></form>`;
  const form=dialog.querySelector("form"),f=form.elements;
  let previous;
  function update(){
    const s=data.sources[f.provider.value],p=f.project.value;
    previous=s?.totals[p]??null;
    dialog.querySelector("#prev").textContent=previous==null?tr`Nothing entered yet`:tr`Last time ${exact(previous)}`+" · "+when(s.dates[p]);
    f.total.value="";
  }
  f.provider.onchange=f.project.onchange=update;
  update();
  dialog.onclose=()=>dialog.remove();
  form.querySelector("button").onclick=()=>dialog.close();
  form.onsubmit=async e=>{
    e.preventDefault();
    const total=Number(f.total.value);
    if(previous!=null && total<previous && !confirm(tr`The new reading is lower. It becomes a new starting point, and earlier increases stay. Continue?`))return;
    const button=form.querySelector(".primary");
    button.disabled=true;
    try{
      await api("usage","POST",{project:f.project.value,provider:f.provider.value,total,previous});
      dialog.close();await refresh();
    }catch(e){form.querySelector('[role="alert"]').textContent=e.message;button.disabled=false;}
  };
  document.body.append(dialog);
  dialog.showModal();
}

// ---- one card per channel: which project, and when

const dot=space=>`<i class="use-dot" data-fill="${fillOf(space)}"></i>`;
const about=(c,x)=>[tr`${brief(x.value)}, ${percent(x.value,c.value)} of all`,...(x.again?[tr`${brief(x.again)} read again`]:[]),...(x.calls&&x.context?[tr`${brief(x.calls)} ${many(brief(x.calls),"answer","answers")}, ${brief(x.context/x.calls)} of context read each time on average`]:[])];
const bar=(fraction,space)=>`<span class="use-bar" data-width="${fraction}" data-fill="${fillOf(space)}"></span>`;
function bars(c){
  const used=c.projects.filter(x=>x.value||x.again);
  return `<div class="use-bars${c.split?" split":""}" role="list">
    <div class="use-head" aria-hidden="true"><span>${tr`Project`}</span><span></span><span>${c.split?tr`New input and output`:tr`Total`}</span><span>${tr`Share`}</span>${c.split?("<span>"+tr`Read again`+"</span>"):""}</div>
    ${used.map(x=>`<div class="use-row" role="listitem" tabindex="0" data-name="${esc(x.name)}" aria-label="${esc(tr`${x.title}: ${about(c,x).join(tr`, `)}`)}">
      <span class="use-name">${dot(x.space)}${esc(x.title)}</span><span class="use-track">${bar(x.value/(used[0].value||1),x.space)}</span>
      <b>${brief(x.value)}</b><span class="use-share">${percent(x.value,c.value)}</span>${c.split?`<span class="use-again"><small>${tr`Read again`} </small>${x.again?brief(x.again):"—"}</span>`:""}</div>`).join("")}</div>`;
}
// Bottom up in a fixed order. Projects without a workspace share the grey one at the top.
function layers(c){
  const own=c.projects.filter(x=>x.space),rest=c.projects.filter(x=>!x.space&&x.columns.some(Boolean));
  const place=x=>{const i=targets.findIndex(t=>t.id===x.space);return i<0?99:i;};
  own.sort((a,b)=>place(a)-place(b));
  if(rest.length)own.push({space:"",title:rest.length>1?tr`Other projects`:rest[0].title,columns:rest[0].columns.map((_,i)=>rest.reduce((n,x)=>n+x.columns[i],0))});
  return own.filter(x=>x.columns.some(Boolean));
}
const hourly=p=>p.key==="1h"||p.key==="24h";
const step=p=>p.key==="1h"?tr`Every 5 minutes`:p.key==="24h"?tr`Per hour`:tr`Per day`;
function slot(p,i){
  const now=i===p.marks.length-2;
  if(hourly(p)){
    // Both 01:00 hours occur when the clocks go back.
    const offset=new Date(p.marks[0]*1000).getTimezoneOffset()!==new Date(p.now*1000).getTimezoneOffset();
    return clock(p.marks[i],offset)+"–"+(now?tr`now`:clock(p.marks[i+1],offset));
  }
  return now?tr`Today so far`:day(p.marks[i]);
}
function columns(p,c){
  const list=layers(c),count=p.marks.length-1,sums=Array.from({length:count},(_,i)=>list.reduce((n,x)=>n+x.columns[i],0));
  if(!list.length)return "";
  const lines=ticks(Math.max(...sums)),top=lines.at(-1),every={"1h":3,"24h":6,"7d":1}[p.key]||Math.ceil(count/7);
  const name=i=>hourly(p)?clock(p.marks[i]):i===count-1?tr`Today`:mark(p.marks[i]);
  return `<div class="use-when"><h4>${step(p)}</h4><div class="use-time"><div class="use-lines" aria-hidden="true">${[0,...lines].map(n=>`<span data-bottom="${n/top}"><small>${n?brief(n):"0"}</small></span>`).join("")}</div>
    <div class="use-plot" tabindex="0" role="group" aria-label="${tr`${short[c.maker]} usage, ${lower(step(p))}. Use the left and right arrow keys to step through`}" data-count="${count}">
    ${sums.map((n,i)=>`<div class="use-slot" data-i="${i}"><div class="use-column" data-height="${n/top}">${list.map(x=>x.columns[i]?`<span data-fill="${fillOf(x.space)}" data-grow="${x.columns[i]}"></span>`:"").join("")}</div>
      ${(count-1-i)%every===0?`<small>${name(i)}</small>`:""}</div>`).join("")}</div></div><p class="use-spoken" aria-live="polite"></p></div>`;
}
const advice=(data,p,c)=>story(data,p,c).map(s=>`<p${s.tone?` data-tone="${s.tone}"`:""}>${s.tone==="warn"?('<span role="img" aria-label="'+tr`Note`+'">⚠</span> '):""}${esc(s.text)}</p>`).join("");
function card(data,p,c){
  return `<article class="card use-card" data-channel="${c.maker}"><div class="use-title"><h3>${short[c.maker]}</h3><b>${brief(c.value)}</b><small>${c.split?tr`tokens of new input, cache writes and output`:tr`tokens, not recorded separately`}</small>
    ${c.again?`<small class="push">${tr`plus ${brief(c.again)} read again`}</small>`:""}</div>
    <div class="use-story">${advice(data,p,c)}</div>
    <div class="use-pictures"><div>${bars(c)}</div>${columns(p,c)}</div></article>`;
}
// Lengths and colours come from data. The page's rules allow no style in the markup, so they are set here.
function measure(root){
  const set=(name,change)=>{for(const e of root.querySelectorAll(`[data-${name}]`))change(e.style,e.dataset[name]);};
  set("mark",(s,v)=>s.left=v+"%");
  set("width",(s,v)=>s.width=100*v+"%");
  set("fill",(s,v)=>s.backgroundColor=v);
  set("grow",(s,v)=>s.flexGrow=v);
  set("height",(s,v)=>s.height=100*v+"%");
  set("bottom",(s,v)=>s.bottom=100*v+"%");
  set("count",(s,v)=>s.gridTemplateColumns=`repeat(${v},minmax(0,1fr))`);
}
// One box for all pictures. It repeats what the rows and the table say, next to the pointer.
function hints(root,p){
  const tip=root.querySelector(".use-tip");
  const visible=()=>tip.showPopover?tip.matches(":popover-open"):!tip.hidden;
  if(!tip.showPopover)tip.hidden=true;
  let on=null,owner=null,open=null,anchor=null;
  const hide=()=>{
    open?.abort();open=null;owner=null;anchor=null;
    if(visible())tip.hidePopover?tip.hidePopover():tip.hidden=true;
    on?.classList.remove("on");on=null;
  };
  const show=(by,at,title,lines,end)=>{
    owner=by;
    tip.innerHTML=`<b>${esc(title)}</b>${lines.map(([space,n,name])=>`<span>${dot(space)}<b>${brief(n)}</b>${esc(name)}</span>`).join("")}${end.map(t=>`<small>${esc(t)}</small>`).join("")}`;
    measure(tip);
    if(!visible())tip.showPopover?tip.showPopover():tip.hidden=false;
    const box=at.getBoundingClientRect(),own=tip.getBoundingClientRect();
    anchor={at,top:box.top,left:box.left};
    if(!open){
      // Touch lifts fire pointerleave and leave focus behind, so keep the box until scroll or a tap outside.
      // Ignore unrelated scroll containers and the queued scroll event from focusing an element into view.
      open=new AbortController();
      const {signal}=open;
      addEventListener("scroll",e=>{
        if(e.target!==window&&e.target!==document&&!e.target?.contains?.(root)&&!e.target?.contains?.(anchor.at))return;
        const now=anchor.at.getBoundingClientRect();
        if(Math.abs(now.top-anchor.top)>1||Math.abs(now.left-anchor.left)>1)hide();
      },{capture:true,passive:true,signal});
      addEventListener("resize",hide,{passive:true,signal});
      document.addEventListener("pointerdown",e=>{if(!tip.isConnected||!root.contains(e.target)||!e.target.closest?.(".use-row,.use-slot"))hide();},{capture:true,signal});
      document.addEventListener("pointercancel",hide,{capture:true,signal});
      document.addEventListener("keydown",e=>{if(e.key==="Escape")hide();},{signal});
    }
    tip.style.left=Math.max(8,Math.min(innerWidth-own.width-8,box.left+box.width/2-own.width/2))+"px";
    tip.style.top=(box.top-own.height-8>70?box.top-own.height-8:Math.min(innerHeight-own.height-8,box.bottom+8))+"px";
  };
  const leave=by=>e=>{if(e.pointerType==="mouse"&&owner===by)hide();};
  const blur=by=>()=>{if(owner===by)hide();};
  for(const c of p.channels){
    const area=root.querySelector(`[data-channel="${c.maker}"]`),plot=area.querySelector(".use-plot"),list=layers(c),last=p.marks.length-2;
    for(const row of area.querySelectorAll(".use-row")){
      const x=c.projects.find(v=>v.name===row.dataset.name);
      let dismissed=false;
      const reveal=()=>{
        dismissed=false;
        on?.classList.remove("on");on=null;
        show(row,row.querySelector(".use-bar"),x.title,[],[...about(c,x),exact(x.value)+" Token"]);
      };
      row.onpointerenter=e=>{if(e.pointerType!=="touch")reveal();};
      row.onpointerdown=e=>{
        if(e.pointerType==="touch"&&owner===row){dismissed=true;hide();}
        else reveal();
      };
      row.onfocus=()=>{if(!dismissed||row.matches(":focus-visible"))reveal();};
      row.onpointerleave=leave(row);
      row.onblur=()=>{dismissed=false;if(owner===row)hide();};
    }
    if(!plot)continue;
    const pick=i=>{
      on?.classList.remove("on");on=plot.querySelector(`[data-i="${i}"]`);on.classList.add("on");
      const lines=list.filter(x=>x.columns[i]).map(x=>[x.space,x.columns[i],x.title]).reverse();
      show(plot,on.firstElementChild,slot(p,i),lines,lines.length?lines.length>1?[tr`${brief(lines.reduce((n,x)=>n+x[1],0))} in all`]:[]:[tr`no usage`]);
      area.querySelector(".use-spoken").textContent=tr`${slot(p,i)}: ${lines.map(x=>x[2]+" "+brief(x[1])).join(tr`, `)||tr`no usage`}`;
    };
    plot.onpointerdown=e=>{
      const s=e.target.closest(".use-slot");
      if(!s)return;
      if(e.pointerType==="touch"&&s===on)hide();
      else if(s!==on||!visible())pick(Number(s.dataset.i));
    };
    plot.onpointermove=e=>{if(e.pointerType!=="touch")plot.onpointerdown(e);};
    plot.onpointerleave=leave(plot);
    plot.onblur=blur(plot);
    plot.onfocus=()=>{if(owner===plot&&on)pick(Number(on.dataset.i));else if(owner!==plot&&plot.matches(":focus-visible"))pick(last);};
    plot.onkeydown=e=>{
      const move={ArrowLeft:-1,ArrowRight:1}[e.key];
      if(e.key==="Escape")hide();
      if(!move)return;
      e.preventDefault();pick(owner===plot&&on?Math.max(0,Math.min(last,Number(on.dataset.i)+move)):last);
    };
  }
  return hide;
}

// ---- exact numbers and where they come from

function tables(data,p){
  return p.channels.map(c=>{
    const s=data.sources[c.maker],list=layers(c);
    const models=c.maker!=="claude"?[]:p.key==="all"&&s.models?Object.entries(s.models).map(([name,counts])=>[name,...counts]):
      Object.entries((p.key==="1h"&&data.modelMinutes?data.modelMinutes:data.models)||{}).map(([name,rows])=>[name,...[1,2,3].map(i=>rows.filter(r=>r[0]>=p.from&&r[0]<=p.now).reduce((n,r)=>n+r[i],0))]);
    const kinds=models
      .filter(r=>r[1]).sort((a,b)=>b[1]-b[2]-a[1]+a[2]).map(([name,all,again,calls])=>[esc(name||tr`not named`),exact(all-again),exact(again),exact(calls)]);
    const none='<span class="meta">'+tr`not recorded separately`+"</span>";
    return `<h3>${short[c.maker]}</h3>`+table([tr`Project`,c.split?tr`New input and output`:tr`Total`,tr`Share`,tr`Read again`,tr`Answers`,tr`Average context per answer`],
      c.projects.map(x=>[`<b>${esc(x.title)}</b>`+(s.manual?`<br><small>${tr`by hand`} · ${when(s.dates[x.name])}</small>`:""),exact(x.value),x.value?roundPercent(100*x.value/c.value,2)+"%":"—",
        c.split?exact(x.again):none,c.calls?exact(x.calls):none,x.calls?exact(Math.round(x.context/x.calls)):c.calls?"—":none]),"")+
      (kinds.length?table([tr`Model`,tr`New input and output`,tr`Read again`,tr`Answers`],kinds,""):"")+
      (list.length?table([tr`Time`,...list.map(x=>x.title)],p.marks.slice(0,-1).map((_,i)=>[slot(p,i),...list.map(x=>exact(x.columns[i]))]),""):"");
  }).join("");
}
function origin(data){
  const missing=makers.filter(k=>!["grok","deepseek"].includes(k)&&!data.limits[k]?.windows?.length);
  return `<p>${tr`Times and dates in the charts are in the time zone of this device. The unit is tokens. “Last hour” has a column for every 5 minutes, “Last 24 hours” one per full hour, and “Last 7 days” is today and the 6 days before. The last column is still running. “All” is the total each source can still find, and its start differs by project. Charts by day only cover what was recorded in the last 32 days.`}</p>
    <p>${tr`The numbers of each provider are drawn apart and never added up. Their tokens differ in size, and some include context that was read again. Comparing them means little, and they cannot be turned into cost or quota.`}</p>
    <p>${tr`For every answer, the AI reads the whole chat so far once more. That is context read again. Claude and Grok record it separately, and the charts show the rest: new input, cache writes and output. Reading again is much cheaper per token, but there is so much of it that it can still be the largest part of the cost, so it is listed beside the charts. The longer a session, the more is read again for each answer.`}</p>
    <p>${tr`The sentences of the analysis follow from the same numbers by fixed rules, without AI. “Speeding up” means the latest stretch was at least 1.5 times as fast as before. How long the quota lasts is worked out from the percentages the account reports. When the speed changes, so does the result.`}</p>
    <p>${tr`Quota also depends on models, cache and other devices, so it cannot be worked out from tokens. ${missing.length?tr`Channels without a quota percentage: ${missing.map(k=>esc(data.providers[k])).join(tr`, `)}.`:""}`}</p>
    <div class="sources">${makers.map(k=>{
      const s=data.sources[k];
      return `<article><h3>${esc(data.providers[k])}</h3><p>${esc((say(data.notes?.[k])||explanations[k])+gaps(s))}</p><small>${s?.at?((s.manual?tr`Entered by hand`:s.records?tr`${s.records} ${many(s.records,"record","records")}`:tr`Counted per answer`)+(s.missing?" · "+tr`${s.missing} without readable usage`:"")+(s.unavailable?(" · "+tr`Read failed. Last result kept. Reload later.`):""))+" · "+tr`since ${when(s.since)}`+" · "+tr`latest ${source(s.at)}`:tr`No records per project yet`}</small></article>`;}).join("")}</div>
    ${byHand(data).length?`<p>${tr`For channels without automatic records you can enter totals yourself. `}<button type="button" class="record">${tr`Entered by hand`}</button></p>`:""}`;
}

export function usagePage(data,refresh){
  const root=document.createElement("div");
  root.className="usage-page";
  const context='<section><div class="section-head"><h2>'+tr`How much the host controller can read at once`+'</h2><a href="#contexts">'+tr`See details ↗`+'</a></div><div class="usage-context" data-context="host">'+tr`Waiting for an update`+"</div><small>"+tr`Tokens last read. See remaining quota above.`+"</small></section>";
  requestAnimationFrame(paintSessions);
  if(!data.at&&!data.balance&&!Object.keys(data.limits||{}).length&&!Object.keys(data.sources||{}).length){
    root.innerHTML=context+empty(tr`Updates after the first reading.`);
    return root;
  }
  // What the owner opens this page for comes first: how much of each account is left, then who used it.
  root.innerHTML='<section class="usage-summary">'+summary(data)+'</section>'+
    prompts(data.prompts)+'<section class="readings">'+readings(data)+'</section><section><div class="section-head"><h2>'+tr`Usage by project`+'</h2>\n    <div class="usage-toolbar" role="group" aria-label="'+tr`Time range`+'">'+Object.entries(ranges).map(([k,s])=>`<button type="button" data-period="${k}">${s}</button>`).join("")+'</div></div>\n    <div class="use-body"></div></section>'+context;
  const body=root.querySelector(".use-body");
  let clear,active,latest=data;
  function draw(){
    clear?.();
    const p=period(latest,state.period);
    active=p;
    root.querySelectorAll("[data-period]").forEach(b=>b.setAttribute("aria-pressed",String(b.dataset.period===state.period)));
    const fold=(name,title,html)=>`<details class="panel" data-fold="${name}"${state.open.has(name)?" open":""}><summary>${title}</summary>${html}</details>`;
    body.innerHTML=`<p class="use-lead">${esc(lead(p))}</p>${p.channels.map(c=>card(latest,p,c)).join("")}
      ${p.unknown.length?`<p class="use-idle">${tr`No records per project yet: ${p.unknown.map(k=>short[k]).join(tr`, `)}`}</p>`:""}
      ${p.channels.length?fold("table",tr`Exact numbers`,tables(data,p)):""}${fold("origin",tr`Where these numbers come from`,origin(data))}<div class="use-tip" popover="manual"></div>`;
    measure(body);clear=hints(root,p);
    for(const d of body.querySelectorAll("[data-fold]"))d.ontoggle=()=>state.open[d.open?"add":"delete"](d.dataset.fold);
    const record=body.querySelector(".record");
    if(record)record.onclick=()=>manualForm(data,refresh);
  }
  root.querySelectorAll("[data-period]").forEach(b=>b.onclick=()=>{state.period=b.dataset.period;draw();});
  // An old number can stand until the window ends, even if the page stays open offline.
  const bind=()=>{
    for(const b of root.querySelectorAll(".grok-reading"))b.onclick=()=>grokForm(refresh);
    for(const b of root.querySelectorAll("[data-reset]"))b.onclick=()=>wishForm(b.dataset.reset,latest.limits[b.dataset.reset],refresh,true);
    for(const b of root.querySelectorAll("[data-wish]"))b.onclick=()=>wishForm(b.dataset.wish,latest.limits[b.dataset.wish],refresh);
    for(const b of root.querySelectorAll(".share-edit"))b.onclick=()=>shareForm(latest,b,refresh);
    if(root.querySelector(".share-edit"))measure(root.querySelector(".readings"));
  };
  bind();
  // The weekly estimate can expire long before the account resets.
  const tomorrow=midnight(data.now,-1);
  const resets=[tomorrow,data.balance?.until,...Object.values(data.sources).map(s=>s.at+601),
    ...Object.values(data.limits).flatMap(a=>[
      a.pace?.earlyReset,a.pace?.until,a.wish?.deadline,a.wish?.until,...a.windows.flatMap(w=>[w.reset,w.editUntil,w.until]),forecast(a,data.now)?.lasts?a.at+FORECAST_AGE+1:0
    ])].filter(t=>t>data.now);
  if(resets.length){
    let next=Math.min(...resets);
    const timer=setInterval(()=>{
      if(!root.isConnected)return clearInterval(timer);
      const now=serverNow()/1000;
      if(now<next)return;
      latest={...data,now};
      root.querySelector(".usage-summary").innerHTML=summary(latest);
      root.querySelector(".readings").innerHTML=readings(latest);
      // Refresh the forecast without disturbing a chart, a tooltip or the period the owner chose.
      if(active.now<tomorrow&&now>=tomorrow)draw();
      else for(const c of active.channels)body.querySelector(`[data-channel="${c.maker}"] .use-story`).innerHTML=advice(latest,active,c);
      bind();
      next=Math.min(...resets.filter(t=>t>now));
      if(!Number.isFinite(next))clearInterval(timer);
    },5000);
  }
  draw();
  return root;
}
