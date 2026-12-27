// One page with three tabs. Reports: milestone reports the controllers wrote with `bin/hub report`.
// Requests: the owner's own words next to the tasks each board created after them. Decisions is in asks.js.
import {serverNow} from "./clock.js";
import {english,formats,many,say,tr} from "./lang.js";
import {ago,api,esc,when} from "./ui.js";
import {targets} from "./targets.js";
import {asksPage} from "./asks.js";
import {gallery} from "./pictures.js";
import {preview,richText} from "./media.js";
import {sayThis} from "./floating.js";
import {other,ownFirst,toRead,whenShown} from "./shown.js";

const clock=at=>formats.time.format(at*1000);
const date=at=>formats.date.format(at*1000);
const short=Object.fromEntries(targets.filter(t=>t.short).map(t=>[t.id,t.short]));
const total=counts=>Object.values(counts).reduce((a,b)=>a+b,0);
function day(at){
  const d=new Date(at*1000).toDateString(),now=new Date(serverNow()),y=new Date(now.getFullYear(),now.getMonth(),now.getDate()-1,12);
  return d===now.toDateString()?tr`Today`:d===y.toDateString()?tr`Yesterday`:date(at);
}
const go=(path,html,cls="soft")=>`<button type="button" class="${cls}" data-go="${esc(path)}">${html}</button>`;
// Host task numbers start with T. Plan numbers are plain digits. Other labels have no page.
const taskPath=(space,id)=>space!=="host"||/^T[1-9][0-9]{0,17}$/.test(id)?"task/"+space+"/"+id:/^[1-9][0-9]{0,17}$/.test(id)?"plan/"+id:"";
// A closed project keeps its reports and answers, but the page no longer has its name.
const named=projects=>id=>projects[id]||tr`${id} (closed)`;
const taskLink=(space,t)=>{
  const to=taskPath(space,t.id),text=t.title===t.id?esc(t.id):`<b>${esc(t.id)}</b>${toRead(t.title,space)}`;
  return to?go(to,text):`<span class="rp-named">${text}</span>`;
};

// The links of a report, right under its title. A file opens in the same window as a file of a chat.
export const reportLinks=(r,space=r.space)=>r.links?.length?`<div class="rp-ways">${r.links.map((l,n)=>{
  const text=`<b>${l.name?toRead(l.name,space):tr`Open`}</b>${l.who?`<small>${toRead(l.who,space)}</small>`:""}`;
  if(l.kind==="web")return /^https?:\/\//i.test(l.to)?`<a class="rp-way" href="${esc(l.to)}" target="_blank" rel="noopener noreferrer" title="${esc(l.to)}">${text}<i aria-hidden="true">↗</i></a>`:"";
  return `<button type="button" class="rp-way" ${l.kind==="file"?`data-way="${r.id}/link/${n}" data-name="${esc(l.to.split("/").at(-1))}"`:`data-go="${esc(l.to)}"`} title="${esc(l.to)}">${text}</button>`;
}).join("")}</div>`:"";
document.addEventListener("click",e=>{
  const way=e.target.closest?.("[data-way]");
  if(way)preview({name:way.dataset.name,link:true},async signal=>{
    const answer=await fetch("/reports/"+way.dataset.way,{signal,redirect:"error",cache:"no-store"});
    return answer.ok?answer.blob():answer.json();
  });
});

// The morning report, see rows() in hub/morning.py. What the program says stands here in both languages, and the words of each AI are shown
// for the project they come from.
const heads={done:tr`Finished and checked`,tried:tr`Tried, and what came out`,stuck:tr`Stuck or late, and why`,today:tr`Today`,waits:tr`Waits for you`,news:tr`Reports of the last day`,
  owed:tr`Results you were promised and do not have yet`,quota:tr`Quota`,storage:tr`Storage`};
// Older reports have only the owner's wall time, "Dec 29, 14:00". In UTC no clock change moves it, and the year does not show.
const wall=()=>new Intl.DateTimeFormat(english?"en-US":"zh-CN",{...formats.day.resolvedOptions(),timeZone:"UTC"});
const moment=text=>{
  const full=/^\d{4}-/.test(text),at=Date.parse(full?text:text.replace(",",", 2024")+" UTC");
  return Number.isNaN(at)?esc(text):(full?formats.exact:wall()).format(at);
};
function morningLine(r,n,seek){
  const words=`<span data-words="${n}"></span>`,number=esc(r.number||"");
  if(r.kind==="growth")return esc(r.project)+" · "+tr`Since yesterday`+" / "+tr`In seven days`+" · "+esc(r.changes).replaceAll(" / missing day"," / "+tr`Missing day`);
  if(r.kind==="disk")return esc(say(`${r.path} has ${r.free} free · Days left ${r.days} · Fastest growth ${r.leader}`));
  if(r.kind==="ask")return `${go(`briefing/decide/${r.space||""}/${number}`,"#"+number,"rp-to")} ${words}`;
  if(r.kind==="report")return words+" "+(seek?`<button type="button" class="rp-to" data-seek="${number}">${tr`report ${number}`}</button>`:go(`briefing/reports/${r.space||""}/${number}`,tr`report ${number}`,"rp-to"));
  if(r.kind==="owed")return `<b>${esc(r.name)}</b> ${words} <small>${tr`promised ${moment(r.when)}`}</small>${number?` <small>#${number}</small>`:""}`;
  if(r.kind==="week")return tr`${esc(r.name)}: quota reset on ${moment(r.when)}, no reading since`;
  if(r.kind==="left")return tr`${esc(r.name)} ${esc(r.left)}% left`+(r.when?tr`, resets ${moment(r.when)}`:"")+(r.old?tr` (old reading)`:"");
  if(r.kind==="money")return tr`${esc(r.name)} ${esc(r.left)} left`+(r.old?tr` (old reading)`:"");
  return r.kind==="more"?tr`${number} more`:words;
}
const notes={silent:tr`The controller gave no lines. This is what its board says.`,broken:tr`Its board could not be read, so finished and stuck work is missing here.`};
function morningBody(box,report,space){
  let html="<section>",list=false;
  report.morning.rows.forEach((r,n)=>{
    const item=!["name","part","same","silent","broken"].includes(r.kind);
    if(item!==list)html+=item?"<ul>":"</ul>";
    list=item;
    html+=item?`<li>${morningLine(r,n,!space||space===r.space)}</li>`:r.kind==="name"?`</section><section data-space="${esc(r.space||"")}"><h4>${esc(r.words)}</h4>`:
      r.kind==="part"?`<h5>${heads[r.part]}</h5>`:r.kind==="same"?`</section><section><p>${tr`Nothing new: ${esc(english?r.words:r.words.replaceAll(", ","\u3001"))}`}</p>`:`<p>${notes[r.kind]}</p>`;
  });
  box.innerHTML=html+(list?"</ul>":"")+"</section>";
  for(const spot of box.querySelectorAll("[data-words]")){
    const r=report.morning.rows[spot.dataset.words];
    whenShown(spot,r.words,r.seat||r.space,text=>richText(spot,text,[],()=>{},false),{item:"report/"+report.id});
  }
}

// Where somebody reads: the first row in sight and how far it is from the top, and what they opened. New reports above it do not
// move it, and pages of older ones are read again until it is there.
const nameOf=row=>row.dataset.report?`[data-report="${row.dataset.report}"]`:`.ta-space[data-space="${row.closest(".ta-space").dataset.space}"] [data-message="${row.dataset.message}"]`;
export function placeOf(root){
  const top=root.getBoundingClientRect().top,rows=[...root.querySelectorAll("[data-report],[data-message]")];
  const first=root.scrollTop>8&&rows.find(row=>row.getBoundingClientRect().bottom>top+1),opened=[];
  // The page of decisions has two of these, each with a class of its own.
  for(const box of root.querySelectorAll(".rp-old[open]"))opened.push("."+[...box.classList].join("."));
  for(const box of root.querySelectorAll(".ta-others[open]"))opened.push(`.ta-space[data-space="${box.closest(".ta-space").dataset.space}"] .ta-others`);
  for(const row of rows){
    if(row.querySelector(".ta-said p:not(.clamp)"))opened.push(nameOf(row)+" [data-all]");
    for(const group of row.querySelectorAll(".ta-group[data-full]"))opened.push(`${nameOf(row)} .ta-group:nth-child(${[...group.parentElement.children].indexOf(group)+1}) [data-rest]`);
  }
  return {top:root.scrollTop,row:first?nameOf(first):"",off:first?first.getBoundingClientRect().top-top:0,opened};
}
export async function backTo(root,{top,row,off,opened}){
  const part=row.startsWith(".ta-space")?root.querySelector(row.split(" ")[0]):root;
  for(let n=0;row&&part&&root.isConnected&&n<20&&!root.querySelector(row);n++){
    const older=part.querySelector(".rp-older:not([hidden])");
    if(!older)break;
    if(older.disabled||await older.onclick()===false)return;
  }
  if(!root.isConnected)return;
  for(const name of opened){
    const node=root.querySelector(name);
    if(node?.matches("details"))node.open=true;else node?.click();
  }
  const found=row&&root.querySelector(row);
  root.scrollTop=found?root.scrollTop+found.getBoundingClientRect().top-root.getBoundingClientRect().top-off:top;
  return !!found;
}

const tabs={reports:tr`Reports`,tasks:tr`Requests`,decide:tr`Decisions`};
export const tabName=tab=>tabs[tab]||tabs.reports;

export async function reportsPage({tab,only,entry,projects,states,toast,issues,unread,decide}){
  const name=named(projects),spaces=Object.keys(projects),space=spaces.includes(only)?only:"";
  if(!Object.hasOwn(tabs,tab))tab="reports";
  const root=document.createElement("div");
  root.className="workspace reports-page";
  const path=(name,s)=>"briefing/"+name+(s?"/"+s:"");
  const first=tab==="reports"?await api("reports"+(space?"/"+space:"")):null;
  root.innerHTML=`<div class="rp-bar"><div class="rp-tabs">${Object.entries(tabs).map(([key,name])=>
      `<button type="button" data-go="${path(key,space)}" aria-pressed="${tab===key}">${name}</button>`).join("")}</div>
    <div class="rp-filter" role="group" aria-label="${tr`Show only one workspace`}">${["",...spaces].map(s=>
      `<button type="button" data-go="${path(tab,s)}" data-space="${s||"all"}" aria-pressed="${s===space}">${s?`<span class="full">${projects[s]}</span><span class="short">${short[s]||projects[s]}</span>`:tr`All`}<i class="rp-count" data-unread="${s}" hidden></i></button>`).join("")}</div></div>
    <div class="rp-body"></div>`;
  const body=root.querySelector(".rp-body");
  const count=told=>counts=>{
    for(const node of root.querySelectorAll("[data-unread]")){
      const n=node.dataset.unread?counts[node.dataset.unread]:0;
      node.hidden=!n;node.textContent=n;
    }
    told(total(counts),counts);
  };
  // With many projects the filter scrolls sideways on a phone. The page is on screen by the next frame.
  requestAnimationFrame(()=>root.querySelector(".rp-filter [aria-pressed=true]")?.scrollIntoView({block:"nearest",inline:"nearest"}));
  if(tab==="tasks")await alignment(body,space?[space]:spaces,{projects,states,toast,single:!!space});
  else if(tab==="decide")await asksPage(body,{...decide,space,entry,projects,name,toast,link:taskLink,count:count(decide.waiting)});
  else reports(body,first,{projects,name,toast,count:count(unread),space,issues});
  if(entry&&tab!=="decide")requestAnimationFrame(async()=>{
    if(!root.isConnected)return;
    if(only&&!space)return toast(name(only));
    if(!/^[1-9][0-9]{0,17}$/.test(entry))return toast(tr`Nothing found`);
    const row=tab==="reports"?`[data-report="${entry}"]`:`[data-message="${entry}"]`;
    if(await backTo(root,{top:0,row,off:12,opened:[]})===false)toast(tr`Nothing found`);
  });
  return root;
}

function reports(body,page,{projects,name,toast,count,space,issues}){
  let items=page.items,next=page.next;
  const list=document.createElement("div"),older=document.createElement("button");
  older.type="button";older.className="soft rp-older";older.textContent=tr`Earlier reports`;
  body.append(list,older);
  if(issues.length)body.insertAdjacentHTML("beforeend",`<details class="rp-old"><summary>${tr`Older records`} · ${tr`${issues.length} ${many(issues.length,"entry","entries")} about the server and due dates`}</summary>${issues.map(i=>`<p><b>${esc(say(i.title))}</b> · ${i.key.startsWith("disk/")?go("storage",esc(say(i.action))):esc(say(i.action))} ${i.key.startsWith("plan/")?go(i.key,tr`See plan`):""}${
      i.key.startsWith("boot/")?`<button type="button" class="soft" data-boot="${i.at}">${tr`Got it`}</button>`:""}</p>`).join("")}</details>`);
  // A power loss stays in the records of the host page. Here the owner can put the notice away.
  body.addEventListener("click",async e=>{
    const b=e.target.closest("[data-boot]");
    if(!b)return;
    b.disabled=true;
    try{
      await api("briefing/seen","POST",{until:Number(b.dataset.boot)});
      issues.splice(issues.findIndex(i=>i.key.startsWith("boot/")),1);
      const box=b.closest(".rp-old");
      b.closest("p").remove();
      box.querySelector("summary").textContent=`${tr`Older records`} · ${tr`${issues.length} ${many(issues.length,"entry","entries")} about the server and due dates`}`;
      box.hidden=!issues.length;
    }catch(err){b.disabled=false;toast(err.message);}
  });
  body.addEventListener("click",e=>{
    const seek=e.target.closest("[data-seek]");
    if(seek)backTo(body.closest(".reports-page"),{top:body.closest(".reports-page").scrollTop,row:`[data-report="${seek.dataset.seek}"]`,off:12,opened:[]});
  });
  count(page.unread);

  // Read means the title stayed on screen for a second. The "new" mark stays until the next visit.
  const timers=new Map(),end=new AbortController();
  function wait(title){
    clearTimeout(timers.get(title));
    timers.set(title,document.hidden?0:setTimeout(()=>read(title),1000));
  }
  // Count a full second in sight after the screen wakes.
  document.addEventListener("visibilitychange",()=>{
    for(const title of timers.keys())wait(title);
  },{signal:end.signal});
  let marks=Promise.resolve();
  const watch=new IntersectionObserver(entries=>{
    for(const {target,isIntersecting,intersectionRatio} of entries){
      if(isIntersecting&&intersectionRatio>=.9&&target.isConnected)wait(target);
      else{clearTimeout(timers.get(target));timers.delete(target);}
    }
  },{threshold:.9});
  async function read(title){
    if(document.hidden)return;
    timers.delete(title);
    if(!title.isConnected)return;
    const item=items.find(i=>i.id===Number(title.closest("[data-report]").dataset.report));
    if(item.read)return watch.unobserve(title);  // Redrawn while the mark was on its way.
    if(item.marking)return;
    item.marking=true;
    // One after the other, so that the last answer has the last number.
    marks=marks.then(async()=>{
      try{
        count((await api("reports/"+item.id,"POST",{seen:true})).unread);
        item.read=true;
        watch.unobserve(title);
      }catch{/* Leave the title under watch for the next visit. */}
      finally{item.marking=false;}
    });
  }
  // The body stays as it was written, so that a picture of the screen can go to others. The morning report is for the owner alone.
  const card=r=>{
    const item="report/"+r.id,title=r.morning?.day?tr`Morning report · ${date(new Date(r.morning.day+"T12:00")/1000)}`:toRead(r.title,r.space,{item}),gist=!r.morning&&toRead(r.summary,r.space,{item,kind:"gist"});
    return `<article class="rp-card" data-space="${r.space}" data-report="${r.id}">
    <div class="rp-where"><b>${esc(name(r.space))}</b>${r.fresh?('<i class="rp-new">'+tr`New`+"</i>"):""}<small>${clock(r.at)} · ${ago(r.at)}</small>${r.morning?"<span data-other></span>":other(item)}${sayThis(r.space,tr`Report “${r.title}”${r.tasks.length?" · "+tr`Task ${r.tasks.map(t=>t.id).join(tr`, `)}`:""}: `)}</div>
    <h3>${title}</h3>${gist?`<p class="rp-gist">${gist}</p>`:""}${reportLinks(r)}${r.morning?"<div class=\"rp-morning\"></div>":`<p>${esc(r.summary)}</p>`}
    ${r.pictures.length?"<div data-gallery></div>":""}
    ${r.tasks.length?`<div class="rp-links">${r.tasks.map(t=>taskLink(r.space,t)).join("")}</div>`:""}</article>`;
  };
  function draw(){
    for(const timer of timers.values())clearTimeout(timer);
    timers.clear();
    let name="";
    const heading=r=>day(r.at)===name?"":`<h2 class="rp-day" data-day="${r.at}">${name=day(r.at)}</h2>`;
    list.innerHTML=items.map(r=>heading(r)+card(r)).join("")||
      `<p class="empty">${tr`${space?projects[space]+(english?": ":" "):""}No reports yet. When something big is done or an important version is out, the controller puts a report here, with pictures if there are any. Small tasks will not bother you.`}</p>`;
    older.hidden=!next;
    for(const node of list.querySelectorAll("[data-report]")){
      const item=items.find(i=>i.id===Number(node.dataset.report));
      if(item.fresh&&!item.read)watch.observe(node.querySelector("h3"));
      const long=node.querySelector(".rp-morning");
      if(long){
        morningBody(long,item,space);
        node.querySelector("[data-other]").outerHTML=other("report/"+item.id);
      }
      node.querySelector("[data-gallery]")?.replaceWith(gallery("/reports/"+item.id,item.title,item.space,item.pictures));
    }
  }
  older.onclick=async()=>{
    older.disabled=true;
    try{
      const more=await api("reports"+(space?"/"+space:"")+"/before/"+next);
      items=[...items,...more.items];next=more.next;draw();
    }catch(err){toast(err.message);return false;}
    finally{older.disabled=false;}
  };
  draw();
  // The word for today becomes the one for yesterday on a page that stays open over midnight.
  const timer=setInterval(()=>{
    if(!body.isConnected){end.abort();watch.disconnect();return clearInterval(timer);}
    for(const h of list.querySelectorAll("[data-day]"))if(h.textContent!==day(h.dataset.day))h.textContent=day(h.dataset.day);
  },60000);
}

const FEW=8;
async function alignment(body,spaces,{projects,states,toast,single}){
  body.innerHTML=`<p class="ta-guide">${tr`What you said, and the tasks that were added to the boards afterwards. `}<b>${tr`Matched by time`}</b>${tr`: tasks created after one message and before the next are listed under it, which can be wrong. `}<b class="sure">${tr`Confirmed by the controller`}</b>${tr`: the controller has checked it.`}</p>`;
  const line=(space,t)=>{
    const to=taskPath(space,t.id),state=t.held?"paused":t.state;
    const html=`<b>${toRead(t.title,space)}</b>${state?`<i class="ta-state" data-state="${esc(state)}">${esc(states[state]||tr`Status unknown`)}</i>`:""}
      <small>${t.title===t.id?"":esc(t.id)+" · "}${esc(t.owner||tr`not assigned yet`)}${t.at?" · "+tr`changed ${ago(t.at)}`:""}</small>`;
    return to?go(to,html,"ta-task"):`<div class="ta-task">${t.title===t.id?`<b>${toRead(t.title,space)}</b>`:html}</div>`;
  };
  const group=(space,name,tasks,sure)=>tasks.length?`<div class="ta-group"><span class="ta-how${sure?" sure":""}">${name} · ${tasks.length}</span>
    ${tasks.slice(0,FEW).map(t=>line(space,t)).join("")}${tasks.length>FEW?`<div hidden>${tasks.slice(FEW).map(t=>line(space,t)).join("")}</div><button type="button" class="ta-more" data-rest>${tr`Show ${tasks.length-FEW} more`}</button>`:""}</div>`:"";
  const row=(space,m,problem)=>{
    const sure=m.tasks.filter(t=>t.confirmed),timed=m.tasks.filter(t=>!t.confirmed);
    return `<div class="ta-row" data-message="${m.id}"><div class="ta-said"><time>${esc(when(m.at))}</time>
        <p class="clamp">${esc((m.text.startsWith("Assigned task: ")?say(m.text):ownFirst(m.text,m.said))||tr`(no text)`)}</p>${m.files?`<small>${tr`with ${m.files} ${many(m.files,"picture or file","pictures or files")}`}</small>`:""}<button type="button" class="ta-more" data-all hidden>${tr`Show all`}</button></div>
      <div class="ta-tasks">${m.understood?`<p class="ta-understood"><span class="ta-how sure">${tr`As the controller understood it`}</span>${toRead(m.understood,space)}</p>`:""}
        ${group(space,tr`Confirmed by the controller`,sure,true)}${group(space,tr`Matched by time`,timed)}
        ${m.tasks.length?"":`<p class="ta-none">${problem?tr`The task board cannot be read right now`:space==="host"?tr`The controller marked nothing for this`:tr`No new tasks`}</p>`}</div></div>`;
  };
  // Offer the whole text only where three lines cut it.
  const cut=new ResizeObserver(entries=>{
    for(const {target} of entries)if(target.classList.contains("clamp"))
      target.closest(".ta-said").querySelector("[data-all]").hidden=target.scrollHeight<=target.clientHeight+1;
  });
  async function section(space){
    const box=document.createElement("section");
    box.className="ta-space";box.dataset.space=space;
    const data=await api("alignment/"+space).catch(err=>{if(err.away)throw err;return {error:err.message};});
    box.innerHTML=`<h2>${projects[space]}</h2>`;
    if(data.error){box.insertAdjacentHTML("beforeend",`<p class="empty">${esc(say(data.error))}</p>`);return box;}
    const rows=document.createElement("div"),older=document.createElement("button");
    if(space==="host")box.insertAdjacentHTML("beforeend",`<p class="ta-note">${tr`${projects.host} has no task board. This lists what you said and what the controller marked for it.`}</p>`);
    if(data.problem)box.insertAdjacentHTML("beforeend",`<p class="ta-note gold">${esc(say(data.problem))}</p>`);
    older.type="button";older.className="soft rp-older";older.textContent=tr`Earlier messages`;
    // Several projects on one page start with the latest few messages each.
    let next=data.next,waiting=single?[]:data.messages.slice(4);
    const show=(messages,problem)=>{
      const from=rows.childElementCount;
      rows.insertAdjacentHTML("beforeend",messages.map(m=>row(space,m,problem)).join(""));
      for(const node of [...rows.children].slice(from))cut.observe(node.querySelector(".clamp"));
      older.hidden=!waiting.length&&!next;
    };
    show(single?data.messages:data.messages.slice(0,4),data.problem);
    if(!data.messages.length)rows.innerHTML=('<p class="empty">'+tr`You have not sent any messages yet.`+"</p>");
    older.onclick=async()=>{
      if(waiting.length){const ready=waiting;waiting=[];show(ready,data.problem);return;}
      older.disabled=true;
      try{const more=await api("alignment/"+space+"/before/"+next);next=more.next;show(more.messages,more.problem);}
      catch(err){toast(err.message);return false;}
      finally{older.disabled=false;}
    };
    box.append(rows,older);
    if(data.others.total){
      const rest=document.createElement("details");
      rest.className="ta-others";
      rest.innerHTML=`<summary>${tr`Other sources`} · ${tr`${data.others.total}${space==="host"?"":tr`, ${data.others.open} unfinished`}`}</summary><p class="ta-note">${tr`From before your first message, or marked by the controller as not asked for by you. Unfinished ones come first.`}</p><div></div>`;
      let loading=false;
      rest.ontoggle=async()=>{
        const list=rest.lastElementChild;
        if(!rest.open||loading||list.childElementCount)return;
        loading=true;
        list.textContent=tr`Loading…`;
        try{list.innerHTML=(await api("alignment/"+space+"/others")).tasks.map(t=>line(space,t)).join("");}
        catch(err){list.textContent="";toast(err.message);rest.open=false;}
        finally{loading=false;}
      };
      box.append(rest);
    }
    return box;
  }
  body.append(...await Promise.all(spaces.map(section)));
  body.onclick=e=>{
    const all=e.target.closest("[data-all]"),rest=e.target.closest("[data-rest]");
    if(all){
      const short=all.closest(".ta-said").querySelector("p").classList.toggle("clamp");
      all.textContent=short?tr`Show all`:tr`Show less`;
    }
    if(rest){rest.previousElementSibling.hidden=false;rest.parentElement.dataset.full="";rest.remove();}
  };
}
