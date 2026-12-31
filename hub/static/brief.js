// Brief: one page per workspace. Three lines for the owner, everything else folded, one file for a successor.
import {serverNow} from "./clock.js";
import {english,large,many,roundPercent,say,starter,tr} from "./lang.js";
import {ago as told,api,contextPercent,esc,hours,reading,scrollStrip,when} from "./ui.js";
import {sayThis} from "./floating.js";
import {reportLinks} from "./places.js";
import {providers,targets} from "./targets.js";
import * as shown from "./shown.js";
const {toRead,other=()=>""}=shown;

const go=(path,html,cls="soft")=>`<button type="button" class="${cls}" data-go="${esc(path)}">${html}</button>`;
const tokens=n=>n>=(english?1e3:1e4)?large(n,Math.round):String(n);
const makers=Object.fromEntries(providers.map(p=>[p.maker,p.name]));
const short=Object.fromEntries(targets.filter(t=>t.short).map(t=>[t.id,t.short]));
const kinds={working:tr`In progress`,quiet:tr`Quiet`,yours:tr`Waiting for you`,blocked:tr`Blocked`,review:tr`In review`,queued:tr`Queued`,paused:tr`Paused`,done:tr`Done in the last 7 days`};
const renew=tr`Please update the brief of this workspace: goal, progress, next steps, what I decided, what must not be touched and the risks, and what a successor needs.`;

// How is it going, what comes next, what do I have to do.
function lines(d,item){
  const q=d.questions,none=d.brief||d.lines.from?tr`Not written.`:tr`Not written yet.`;
  const mine=q.problem?esc(say(q.problem)):q.total?tr`${q.total} ${many(q.total,"thing needs","things need")} your decision${q.items[0].waits?tr`, and work is waiting for it`:""}${q.total>1?tr`. Most urgent: `:tr`: `}${toRead(q.items[0].question,q.items[0].seat||d.space,{item})}`:tr`Nothing for you to do right now.`;
  return `<dl class="bf-lines"><div><dt>${tr`Now`}</dt><dd>${d.lines.now?toRead(starter(d.lines.now),d.space,{item}):none}</dd></div><div><dt>${tr`Next step`}</dt><dd>${d.lines.next?toRead(starter(d.lines.next),d.space,{item}):none}</dd></div>
    <div class="${q.total?"mine":""}"><dt>${tr`For you`}</dt><dd>${mine}${q.total?go("briefing/decide/"+d.space+(q.items[0].id?"/"+q.items[0].id:""),tr`Answer →`,"bf-answer"):""}</dd></div></dl>`;
}
export const freshly=(d,age=told)=>esc(say(d.running)).replace(/\[(\d+)\]/g,(_,at)=>age(Number(at)));
const fresh=(d,item)=>`<p class="bf-fresh" data-behind="${d.behind}"><span>${freshly(d)}${d.brief?"":{board:tr` Both entries come from the board.`,todo:tr` Both entries come from the task list.`,report:tr` First line from the latest report.`}[d.lines.from]||""}</span>${
  d.behind?sayThis(d.space,renew,tr`Ask controller to update`):""}${other(item)}</p>`;

const fold=(name,hint,html)=>`<details><summary><b>${name}</b><span>${hint}</span></summary><div>${html}</div></details>`;
const list=(rows,kind="ul",none=tr`None.`)=>rows.length?`<${kind}>${rows.map(r=>`<li>${r}</li>`).join("")}</${kind}>`:`<p>${none}</p>`;
function written(b,space){
  const item="brief/written/"+space+"/"+b.id,own=text=>toRead(text,space,{item});
  const count=(rows,said=n=>tr`${n} ${many(n,"entry","entries")}`)=>rows.length?said(rows.length):tr`Nothing written`;
  const body=fold(tr`Goal`,own(b.goal),`<p>${own(b.goal)}</p>`)+
    fold(tr`Progress`,count(b.state),list(b.state.map(own)))+
    fold(tr`Next`,count(b.next,n=>tr`${n} ${many(n,"step","steps")}`),list(b.next.map(own),"ol"))+
    fold(tr`What you decided`,count(b.decided),list(b.decided.map(d=>`<time>${esc(d.date)}</time>${own(d.text)}`),"ul",tr`Not written.`))+
    fold(tr`Do not touch, and risks`,count(b.holds),list(b.holds.map(own),"ul",tr`Not written.`))+
    fold(tr`For a successor`,count(b.onward),list(b.onward.map(line=>/\s--[a-z]/i.test(line)?esc(line):own(line)),"ul",tr`Not written.`));
  return other(item)+body;
}
// Each value comes with its own age. One that cannot be read says so. `more`: folds that only one installation has.
function seen(d,more=""){
  const item="brief/seen/"+d.space,own=text=>toRead(text,d.space,{item});
  // Only an option came from the AI. An older server gives the two parts together.
  const reply=i=>i.words===undefined?esc(i.answer):[i.choice&&toRead(i.choice,i.seat||d.space,{item}),esc(!english&&i.said||i.words||"")].filter(Boolean).join(". ");
  const add=(name,value,call)=>fold(name,...(value?.problem?[tr`Read failed. Content unchanged. Reload the page.`,`<p>${esc(say(value.problem))}</p>`]:call(value)));
  const body=add(tr`Current work`,d.work,w=>{
    const count=(names,mark)=>names.filter(k=>w.counts[k]).map(k=>`${kinds[k]} ${w.counts[k]}`).join(mark);
    if(w.open)return [Object.entries(w.states).map(([name,n])=>`${esc(say(name))} ${n}`).join(" · ")||tr`Nothing unfinished`,
      list(w.open.slice(0,5).map(t=>`<b>${own(t.title)}</b>${esc(say(t.state))}${t.code==="waiting"&&t.note?tr`: ${own(t.note)}`:""} · ${esc(t.owner||tr`the controller itself`)} · ${told(t.at)}`))+go("tasks/"+d.space,tr`${w.total>5?tr`${w.total-5} more. `:""}See the task list →`)];
    return w.counts?[count(["working","yours","blocked","review"]," · ")||(w.total?tr`Nothing in progress`:tr`No tasks yet`),
      list(w.working.map(t=>`<b>${own(t.title||t.id)}</b>${esc(t.owner||tr`nobody named`)} · ${told(t.at)}`))+`<p>${count(Object.keys(kinds),tr`, `)}</p>`+go("tasks/"+d.space,tr`See the task list →`)]:
      [w.total?tr`${w.total} ${many(w.total,"entry","entries")} in 7 days`:tr`No entries`,"<p>"+tr`This workspace has no task board.`+"</p>"+go("tasks/"+d.space,tr`See reports and marks →`)];
  })+add(tr`Latest reports`,d.reports,r=>[r.length?`<span class="bf-cut">${own(r[0].title)}</span><span class="bf-at">· ${told(r[0].at)}</span>`:tr`None`,
    list(r.map(i=>`${i.id?go("briefing/reports/"+d.space+"/"+i.id,own(i.title)):own(i.title)} · ${told(i.at)}${reportLinks(i,d.space,item)}`))+go("briefing/reports/"+d.space,tr`See reports →`)]
  )+add(tr`Your latest answers`,d.answers,a=>[a.length?told(a[0].at):tr`None`,list(a.map(i=>`${toRead(i.question,i.seat||d.space,{item})} <b>${reply(i)}</b>${told(i.at)}`))]
  )+add(tr`Quota`,d.quota,q=>{
    const all=Object.entries(q).filter(([,a])=>"left" in a),name=k=>makers[k]||esc(k),b=q.deepseek?.balance;
    const money=b?[`<b>DeepSeek</b>${reading(b,tr`balance`+" "+[b,...b.others||[]].map(m=>esc(m.sign)+m.total.toFixed(2)).join(" + "))} · ${tr`read ${told(b.at)}`}`]:[];
    return [all.map(([k,a])=>`${name(k)} ${a.reset&&a.reset*1000<=serverNow()?tr`out of date`:reading(a,tr`${roundPercent(a.left)}% left`)}`).join(" · ")||tr`unknown`,
      list([...all.map(([k,a])=>`<b>${name(k)}</b>${reading(a,tr`${a.left}% left`)} · ${a.reset?tr`resets ${esc(when(a.reset))}`:tr`reset time unknown`} · ${told(a.at)}${a.manual?tr` entered by hand`:tr` read`}`),...money],"ul",tr`No reading.`)];
  })+add(tr`Version`,d.git,g=>[g.dirty==null?esc(say(g.state)||tr`unknown`):g.dirty?tr`${g.dirty} uncommitted`:tr`All committed`,
    list([tr`Folder ~/${esc(g.folder)}`,g.branch&&tr`Branch ${esc(g.branch)}`,g.commit?(g.subject?tr`Last commit ${told(g.commit)}: ${esc(g.subject)}`:tr`Last commit ${told(g.commit)}`):esc(say(g.state)||tr`Status unknown`),
      g.dirty!=null&&tr`${g.dirty} uncommitted ${many(g.dirty,"change","changes")}`,g.at?tr`read ${told(g.at)}`:tr`not read yet`].filter(Boolean))]
  )+more+add(tr`Controller’s session`,d.session,s=>{
    if("began" in s)return [tr`Controller`+" · Codex",list([s.began?tr`Codex has been the controller since ${told(s.began)}`:tr`Codex selected. Waiting for startup.`])];
    const part=contextPercent(s),known=part!=null;
    return [`${esc(s.model)} · ${known?tr`${roundPercent(part)}% of context used`:tr`context unknown`}`,
      list([tr`${esc(s.model)}, reasoning effort ${esc(s.effort)}`,known?tr`Context ${tokens(s.used)}, compacted at ${tokens(s.size)}`:tr`context unknown`,s.at?tr`last active ${told(s.at)}`:tr`no recorded activity`,
        worn(s.health,"worked",()=>tr`Worked`,hours),worn(s.health,"compactions",()=>tr`Context compacted`,n=>tr`${n} ${many(n,"time","times")}`)])+go("tasks/sessions",tr`See all sessions →`)];
  });
  return other(item)+body;
}

const worn=(h,key,name,text)=>name()+(h?.[key]==null?tr`: unknown`:(h.since?(english?" ":"")+tr`at least`+" ":" ")+text(h[key]));

// The panel at the upper right: the same three lines, and the way to the page.
export async function briefCard(space){
  const d=await api("brief/"+space,"GET",null,{"X-Short":"1"});
  const item="brief/panel/"+space;
  return {data:d,html:()=>`<section class="bf-card" data-space="${space}">${lines(d,item)}${fresh(d,item)}<div class="bf-links">${go("brief/"+space,tr`Read the whole brief →`)}${go("briefing",tr`Reports`)}</div></section>`};
}

export async function briefPage({space,projects,toast}){
  const root=document.createElement("div");
  root.className="workspace bf-page";
  const item="brief/summary/"+space;
  const d=await api("brief/"+space);
  const more=d.more?(await import("./own-brief.js")).folds(d.more,{fold,list,go}):"";
  root.innerHTML=`<div class="bf-tools"><div class="bf-filter ov-filter" role="group" aria-label="${tr`Choose a workspace`}">${Object.entries(projects).map(([s,name])=>
      `<button type="button" data-go="brief/${s}" data-space="${s}" aria-pressed="${s===space}"><span class="full">${esc(name)}</span><span class="short">${esc(short[s]||name)}</span></button>`).join("")}</div></div>
    <section class="bf-top panel" data-space="${space}">${lines(d,item)}${fresh(d,item)}</section>
    <div class="bf-cols" data-space="${space}"><section class="panel"><h2>${tr`From the controller`} <small>${d.brief?tr`written ${told(d.brief.at)}${d.brief.checked>d.brief.at?tr`, checked ${told(d.brief.checked)}`:""}`:tr`not written yet`}</small></h2>${d.brief?written(d.brief,space):("<p>"+tr`Once the controller writes it, the goal, progress, next steps, your decisions and the risks are all here.`+"</p>")}
      <div class="bf-links bf-hand"><span>${tr`Share the full brief for handover`}</span><button type="button" class="soft" data-act="copy">${tr`Copy`}</button><button type="button" class="soft" data-act="save">${tr`Save as file`}</button></div></section>
      <section class="panel"><h2>${tr`Checked automatically`} <small>${tr`read ${told(d.at)}. Each entry also shows its own time`}</small></h2>${seen(d,more)}</section></div>
    ${d.versions.length>1?`<details class="bf-old"><summary>${tr`Earlier versions`} · ${d.versions.length-1}</summary><div class="bf-links">${d.versions.slice(1).map(v=>
      `<button type="button" class="soft" data-version="${v.id}">${esc(when(v.at))}</button>`).join("")}</div><div class="bf-cols"></div></details>`:""}`;
  scrollStrip(root.querySelector(".bf-filter"));
  let selected=0;
  root.addEventListener("click",async e=>{
    const act=e.target.closest("[data-act]")?.dataset.act,old=e.target.closest("[data-version]");
    if(!act&&!old)return;
    const turn=old?++selected:0;
    try{
      if(old){
        const version=await api("brief/"+space+"/"+old.dataset.version);
        if(turn!==selected)return;
        root.querySelector(".bf-old>.bf-cols").innerHTML=`<section class="panel"><h2>${tr`Version of ${esc(old.textContent)}`}</h2>${written(version,space)}</section>`;
        return;
      }
      if(act==="copy"){
        // Safari expires the click gesture after an awaited fetch, so start the clipboard write before waiting.
        if(typeof ClipboardItem==="function"&&navigator.clipboard?.write){
          let fail;
          await navigator.clipboard.write([new ClipboardItem({"text/plain":api("brief/"+space+"/export").then(r=>new Blob([r.text],{type:"text/plain"}),e=>{fail=e;throw e;})})]).catch(e=>{throw fail||e;});
        }else await navigator.clipboard.writeText((await api("brief/"+space+"/export")).text);
        toast(tr`The whole brief is copied. You can paste it into the new session.`);return;
      }
      const {name,text}=await api("brief/"+space+"/export");
      const link=document.createElement("a");
      link.href=URL.createObjectURL(new Blob([text],{type:"text/markdown"}));link.download=name;link.click();
      setTimeout(()=>URL.revokeObjectURL(link.href),1000);
    }catch(err){if(!old||turn===selected)toast(err.message||tr`Action incomplete. Result unknown. Check the latest record.`);}
  });
  return root;
}
