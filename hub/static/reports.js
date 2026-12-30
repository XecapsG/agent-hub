// One page with three tabs. Reports: milestone reports the controllers wrote with `bin/hub report`.
// Requests: the owner's own words next to the tasks each board created after them. Decisions is in asks.js.
import {serverNow} from "./clock.js";
import {english,formats,many,say,tr} from "./lang.js";
import {ago,api,esc,scrollStrip,when} from "./ui.js";
import {targets} from "./targets.js";
import {asksPage} from "./asks.js";
import {gallery} from "./pictures.js";
import {richText} from "./media.js";
import {backTo,reportLinks,tabs} from "./places.js";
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
const taskLink=(space,t,item)=>{
  const to=taskPath(space,t.id),text=t.title===t.id?esc(t.id):`<b>${esc(t.id)}</b>${toRead(t.title,space,{item})}`;
  return to?go(to,text):`<span class="rp-named">${text}</span>`;
};

// The morning report, see rows() in hub/morning.py. What the program says stands here in both languages, and the words of each AI are shown
// for the project they come from.
const heads={running:tr`Running`,done:tr`Finished and checked`,tried:tr`Tried, and what came out`,stuck:tr`Stuck or late, and why`,today:tr`Today`,waits:tr`Waits for you`,news:tr`Reports of the last day`,
  owed:tr`Results you were promised and do not have yet`,quota:tr`Quota`,storage:tr`Storage`};
// Older reports have only the owner's wall time: month, day, hour and minute. In UTC no clock change moves it, and the year does not show.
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
const notes={silent:tr`The controller gave no lines. This is what its board says.`,broken:tr`Board unavailable. Completed and stuck tasks omitted. Reload later.`};
// One example per answer, with room for the four labels, counts and date.
// Limit the displayed reading too. The full line keeps its own translation and origin.
function excerpt(text,words=16,chars=100){
  const line=text.trim().replace(/\s+/g," "),start=[...line].slice(0,chars).join("");
  const extra=[...start.matchAll(/\p{Script=Han}|[^\s\p{Script=Han}]+/gu)][words];
  const cut=start.slice(0,extra?.index).trimEnd();
  return cut===line?line:cut+"…";
}
function morningShort(box,report){
  const labels={done:tr`Finished`,running:heads.running,waits:tr`Waiting for you`,risk:tr`At risk`};
  const previews=new Map(),first={},counts={done:0,running:0,waits:0,risk:0};
  let part="",name="";
  for(const r of report.morning.rows){
    if(r.kind==="name"){name=r.words;part="";continue;}
    if(r.kind==="part"){part=r.part;continue;}
    let key=part==="stuck"?"risk":part,local="";
    if(r.kind==="broken")local=tr`The task board cannot be read right now. Check again later`;
    else if(r.kind==="disk")local=r.path+" "+tr`${r.free} free`;
    else if(r.kind==="left"&&!r.old&&Number(r.left)<15)local=tr`${r.name} ${r.left}% left`;
    if(local)key="risk";
    if(!Object.hasOwn(counts,key))continue;
    if(r.kind==="more"){counts[key]+=Number(r.number);continue;}
    if(!local&&r.kind!=="line"&&r.kind!=="ask")continue;
    counts[key]++;
    first[key]??={r,name,local};
  }
  for(const [key,label] of Object.entries(labels)){
    const line=document.createElement("div"),one=first[key],more=counts[key]-1;
    line.innerHTML=`<b>${label}</b> <span></span>`+(more>0?` <small>· ${tr`${more} more`}</small>`:"");
    box.append(line);
    const spot=line.querySelector("span");
    if(!one){spot.textContent=tr`None reported`;continue;}
    const {r,name,local}=one;
    const prefix=name?excerpt(name,5,28)+" · ":"";
    const draw=text=>{spot.textContent=excerpt(prefix+text);};
    if(local)draw(local);
    else previews.set(r,{spot,draw});
    if(r.kind==="ask"&&r.space)line.insertAdjacentHTML("beforeend"," "+go(`briefing/decide/${r.space}/${r.number}`,"#"+esc(r.number),"rp-to"));
  }
  return previews;
}
function morningBody(box,report,space,previews){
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
    const r=report.morning.rows[spot.dataset.words],front=previews.get(r);
    // Bind once, on the visible copy. A reading switch updates both.
    whenShown(front?.spot||spot,r.words,r.seat||r.space,text=>{
      front?.draw(text);
      richText(spot,text,[],()=>{},false);
    },{item:"report/"+report.id});
  }
}

export async function reportsPage({tab,only,entry,projects,states,toast,issues,unread,decide}){
  const name=named(projects),spaces=Object.keys(projects),space=spaces.includes(only)?only:"";
  if(!Object.hasOwn(tabs,tab))tab="reports";
  const root=document.createElement("div");
  root.className="workspace reports-page";
  const path=(name,s)=>"briefing/"+name+(s?"/"+s:"");
  // Start at the requested report. A deep link should not load every newer page or mark it read.
  const before=/^[1-9][0-9]{0,17}$/.test(entry)?"/before/"+(BigInt(entry)+1n):"";
  const first=tab==="reports"?await api("reports"+(space?"/"+space:"")+before):null;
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
  if(tab==="tasks")await alignment(body,space?[space]:spaces,{projects,states,toast,single:!!space,entry});
  else if(tab==="decide")await asksPage(body,{...decide,space,entry,projects,name,toast,link:taskLink,count:count(decide.waiting)});
  else{
    const folded=reports(body,first,{projects,name,toast,count:count(unread),space,issues});
    // A link from a task or a search can lead to one of those with nothing to open.
    if(before&&first.items[0]?.id!==Number(entry))await folded(entry);
  }
  if(entry&&tab!=="decide")requestAnimationFrame(async()=>{
    if(!root.isConnected)return;
    if(only&&!space)return toast(name(only));
    if(!/^[1-9][0-9]{0,17}$/.test(entry))return toast(tr`Nothing found`);
    const row=tab==="reports"?`[data-report="${entry}"]`:`[data-message="${entry}"]`;
    // A search hit can be in the folded body. Open just the linked report.
    const opened=tab==="reports"?[row+" .rp-details"]:[];
    if(await backTo(root,{top:0,row,off:12,opened})===false)toast(tr`Nothing found`);
  });
  // With many projects the filter scrolls sideways on a phone. Only now the page is about to stand in the document, however long its list took.
  scrollStrip(root.querySelector(".rp-filter"));
  return root;
}

function reports(body,page,{projects,name,toast,count,space,issues}){
  let items=page.items,next=page.next;
  const list=document.createElement("div"),older=document.createElement("button");
  older.type="button";older.className="soft rp-older";older.textContent=tr`Earlier reports`;
  // Reports of before with nothing to open: one line at the end, read when somebody opens it.
  const bare=document.createElement("details"),rest=document.createElement("div"),further=document.createElement("button");
  let left=[],after=null;
  bare.className="rp-bare";bare.hidden=!page.without;
  bare.innerHTML=`<summary>${tr`Without a result (${page.without})`}</summary>`;
  further.type="button";further.className="soft rp-older";further.textContent=tr`Earlier reports`;further.hidden=true;
  bare.append(rest,further);
  body.append(list,older);
  const without=async from=>{
    const more=await api("reports-without"+(space?"/"+space:"")+(from?"/before/"+from:""));
    left=[...left,...more.items];after=more.next;
    let name="";
    rest.innerHTML=left.map(r=>(day(r.at)===name?"":`<h2 class="rp-day" data-day="${r.at}">${name=day(r.at)}</h2>`)+card(r)).join("");
    further.hidden=!after;
  };
  const press=(button,from)=>async()=>{
    button.disabled=true;
    try{await without(from());}catch(err){toast(err.message);return false;}finally{button.disabled=false;}
  };
  further.onclick=press(further,()=>after);
  bare.addEventListener("toggle",()=>{if(bare.open&&!left.length)press(bare,()=>"")();});
  const folded=async entry=>{
    if(!page.without||left.some(r=>r.id===Number(entry)))return;
    try{
      const found=(await api("reports-without"+(space?"/"+space:"")+"/before/"+(BigInt(entry)+1n))).items[0]?.id===Number(entry);
      if(!found)return;
      left=[];await without(BigInt(entry)+1n);bare.open=true;
    }catch(err){toast(err.message);}
  };
  function issue(i){
    const title=say(i.title),impact=say(i.impact)||"",action=say(i.action);
    const next=i.key.startsWith("disk/")?go("storage",esc(action)):esc(action);
    const extra=i.key.startsWith("plan/")?go(i.key,tr`See plan`):i.key.startsWith("boot/")?
      '<button type="button" class="soft" data-boot="'+esc(i.at)+'">'+tr`Got it`+'</button>':"";
    // Keep the action visible even for a long service or folder name.
    const room=Math.max(8,139-impact.length-action.length-(extra?24:7));
    const tail=Math.min(24,Math.floor(room/2)),letters=[...title];
    const label=letters.length>room?letters.slice(0,room-tail-1).join("")+"…"+letters.slice(-tail).join(""):title;
    return '<p><b title="'+esc(title)+'">'+esc(label)+'</b> · '+(impact?esc(impact)+' · ':"")+next+' '+extra+'</p>';
  }
  if(issues.length)body.insertAdjacentHTML("beforeend",`<details class="rp-old"><summary>${tr`Older records`} · ${tr`${issues.length} ${many(issues.length,"entry","entries")} about the server and due dates`}</summary>${issues.map(issue).join("")}</details>`);
  body.append(bare);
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
  body.addEventListener("click",async e=>{
    const seek=e.target.closest("[data-seek]");
    if(seek&&!items.some(i=>i.id===Number(seek.dataset.seek)))await folded(seek.dataset.seek);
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
    const tasks=r.tasks.map(t=>taskLink(r.space,t,item)).join("");
    const links=reportLinks(r,r.space,item)+(tasks?`<div class="rp-links">${tasks}</div>`:"");
    return `<article class="rp-card" data-space="${r.space}" data-report="${r.id}">
    <h3>${title}</h3>${r.morning?'<div class="rp-short"></div>':links}
    <details class="rp-details"><summary>${tr`Details`}</summary>
    ${r.morning?links+'<div class="rp-morning"></div>':`${gist?`<p class="rp-gist">${gist}</p>`:""}<p>${esc(r.summary)}</p>`}
    ${r.pictures.length?"<div data-gallery></div>":""}
    </details>
    <div class="rp-where"><b>${esc(name(r.space))}</b>${r.fresh?('<i class="rp-new">'+tr`New`+"</i>"):""}<small>${clock(r.at)} · ${ago(r.at)}</small>${r.morning?"<span data-other></span>":other(item)}${sayThis(r.space,tr`Report “${r.title}”${r.tasks.length?" · "+tr`Task ${r.tasks.map(t=>t.id).join(tr`, `)}`:""}: `)}</div></article>`;
  };
  function draw(){
    for(const timer of timers.values())clearTimeout(timer);
    timers.clear();
    let name="";
    const heading=r=>day(r.at)===name?"":`<h2 class="rp-day" data-day="${r.at}">${name=day(r.at)}</h2>`;
    const opened=new Set([...list.querySelectorAll(".rp-details[open]")].map(el=>el.closest("[data-report]").dataset.report));
    list.innerHTML=items.map(r=>heading(r)+card(r)).join("")||
      `<p class="empty">${tr`${space?projects[space]+(english?": ":" "):""}No reports yet. The controller reports milestones and major releases, with pictures when available.`}</p>`;
    older.hidden=!next;
    for(const node of list.querySelectorAll("[data-report]")){
      const item=items.find(i=>i.id===Number(node.dataset.report));
      if(item.fresh&&!item.read)watch.observe(node.querySelector("h3"));
      if(opened.has(node.dataset.report))node.querySelector(".rp-details").open=true;
      const long=node.querySelector(".rp-morning");
      if(long){
        const previews=morningShort(node.querySelector(".rp-short"),item);
        morningBody(long,item,space,previews);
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
    for(const h of body.querySelectorAll("[data-day]"))if(h.textContent!==day(h.dataset.day))h.textContent=day(h.dataset.day);
  },60000);
  return folded;
}

const FEW=8;
// A task can refer to a record far behind the first page. Skip straight to its id.
async function firstPage(path,entry){
  const data=await api(path);
  if(data.next&&/^[1-9][0-9]{0,17}$/.test(entry)&&BigInt(entry)<BigInt(data.next))return api(path+"/before/"+(BigInt(entry)+1n));
  return data;
}

async function alignment(body,spaces,{projects,states,toast,single,entry}){
  body.innerHTML=`<p class="ta-guide">${tr`Your messages and new tasks. `}<b>${tr`Matched by time`}</b>${tr` links tasks to the preceding message and may be wrong. `}<b class="sure">${tr`Confirmed by the controller`}</b>${tr` means the match was checked.`}</p>`;
  const line=(space,t,item)=>{
    const to=taskPath(space,t.id),state=t.held?"paused":t.state;
    const html=`<b>${toRead(t.title,space,{item})}</b>${state?`<i class="ta-state" data-state="${esc(state)}">${esc(states[state]||tr`Status unknown`)}</i>`:""}
      <small>${t.title===t.id?"":esc(t.id)+" · "}${esc(t.owner||tr`not assigned yet`)}${t.at?" · "+tr`changed ${ago(t.at)}`:""}</small>`;
    return to?go(to,html,"ta-task"):`<div class="ta-task">${t.title===t.id?`<b>${toRead(t.title,space,{item})}</b>`:html}</div>`;
  };
  const group=(space,name,tasks,sure,item)=>tasks.length?`<div class="ta-group"><span class="ta-how${sure?" sure":""}">${name} · ${tasks.length}</span>
    ${tasks.slice(0,FEW).map(t=>line(space,t,item)).join("")}${tasks.length>FEW?`<div hidden>${tasks.slice(FEW).map(t=>line(space,t,item)).join("")}</div><button type="button" class="ta-more" data-rest>${tr`Show ${tasks.length-FEW} more`}</button>`:""}</div>`:"";
  const row=(space,m,problem)=>{
    const item="alignment/"+space+"/"+m.id;
    const sure=m.tasks.filter(t=>t.confirmed),timed=m.tasks.filter(t=>!t.confirmed);
    return `<div class="ta-row" data-message="${m.id}"><div class="ta-said"><time>${esc(when(m.at))}</time>
        <p class="clamp">${esc((m.text.startsWith("Assigned task: ")?say(m.text):ownFirst(m.text,m.said))||tr`(no text)`)}</p>${m.files?`<small>${tr`with ${m.files} ${many(m.files,"picture or file","pictures or files")}`}</small>`:""}<button type="button" class="ta-more" data-all hidden>${tr`Show all`}</button></div>
      <div class="ta-tasks">${m.understood?`<p class="ta-understood"><span class="ta-how sure">${tr`As the controller understood it`}</span>${toRead(m.understood,space,{item})}</p>`:""}
        ${group(space,tr`Confirmed by the controller`,sure,true,item)}${group(space,tr`Matched by time`,timed,false,item)}${(m.nothing||[]).map(text=>`<p class="as-needless">${tr`Not a task`} · ${toRead(text,space,{item})}</p>`).join("")}${other(item)}
        ${m.tasks.length?"":`<p class="ta-none">${problem?tr`Board unavailable. No update. Reload later.`:space==="host"?tr`The controller marked nothing for this`:tr`No new tasks`}</p>`}</div></div>`;
  };
  // Offer the whole text only where three lines cut it.
  const cut=new ResizeObserver(entries=>{
    for(const {target} of entries)if(target.classList.contains("clamp"))
      target.closest(".ta-said").querySelector("[data-all]").hidden=target.scrollHeight<=target.clientHeight+1;
  });
  async function section(space){
    const box=document.createElement("section");
    box.className="ta-space";box.dataset.space=space;
    const data=await firstPage("alignment/"+space,single&&entry).catch(err=>{if(err.away)throw err;return {error:err.message};});
    box.innerHTML=`<h2>${projects[space]}</h2>`;
    if(data.error){box.insertAdjacentHTML("beforeend",`<p class="empty">${esc(say(data.error,tr`Could not load new content. Nothing updated. Reload the page.`))}</p>`);return box;}
    const rows=document.createElement("div"),older=document.createElement("button");
    if(space==="host")box.insertAdjacentHTML("beforeend",`<p class="ta-note">${tr`${projects.host} has no board. Here are messages and controller matches.`}</p>`);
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
    if(!data.messages.length)rows.innerHTML=('<p class="empty">'+tr`No messages sent yet.`+"</p>");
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
        try{
          const item="alignment/"+space+"/others",rows=(await api("alignment/"+space+"/others")).tasks.map(t=>line(space,t,item)).join("");
          list.innerHTML=other(item)+rows;
        }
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
