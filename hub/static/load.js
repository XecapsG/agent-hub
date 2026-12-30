// Who uses this computer: four bars divided by project, a row for each project, and what may be stuck. It only shows.
import {english,formats,many,roundPercent,say,tr} from "./lang.js";
import {ago,api,empty,isOld,sampled,stale} from "./ui.js";
import {targets} from "./targets.js";

// The colour of a project in charts, from the table in hub/targets.py. It belongs to the project, never to its place in a
// list. Text keeps the normal ink.
const OTHER="#8b90a6";
export const fillOf=id=>targets.find(t=>t.id===id)?.fill||OTHER;

const allMeasures=[["cpu",tr`CPU`],["memory",tr`Memory`],["graphics",tr`GPU compute`],["video",tr`GPU memory`]];
const GB=2**30;
const percent=v=>v==null?"—":v>0&&v<1?tr`under 1%`:roundPercent(v)+"%";
const few=v=>v>=10?Math.round(v):Number(v.toFixed(1));
const cores=v=>tr`${few(v)} ${many(few(v),"core","cores")}`;
const size=v=>(v>=10*GB?Math.round(v/GB):Number((v/GB).toFixed(1)))+" GB";
const video=mib=>size(mib*2**20);
const span=seconds=>{
  const minutes=Math.max(1,Math.round(seconds/60)),hours=Math.floor(minutes/60);
  return hours?tr`${hours} h${minutes%60&&hours<10?" "+tr`${minutes%60} min`:""}`:tr`${minutes} min`;
};
const amount={cpu:r=>r.cpu>=.1?tr`about ${cores(r.cpu)}`:"",memory:r=>r.memory>=GB/10?size(r.memory):"",graphics:()=>"",video:r=>r.video>=100?video(r.video):""};
// What belongs to nobody is a darker grey than a small project without a colour of its own.
const colour=row=>row.space?fillOf(row.space):row.key?OTHER:"#646a82";
// Near-black or white, whichever reads better on the fill.
function ink(hex){
  const [r,g,b]=[1,3,5].map(i=>parseInt(hex.slice(i,i+2),16)/255).map(c=>c<=.04045?c/12.92:((c+.055)/1.055)**2.4);
  return .2126*r+.7152*g+.0722*b>.18?"#0b0b14":"#fff";
}
function make(tag,name,text){
  const el=document.createElement(tag);
  if(name)el.className=name;
  if(text!=null)el.textContent=text;
  return el;
}
function dot(row){
  const el=make("i","load-dot");
  el.style.background=colour(row);
  return el;
}

// A block shows its number only where it fits with room at both ends. Seen first when the bar gets its place, and again when the window changes.
const fit=new ResizeObserver(bars=>{
  const range=document.createRange();
  for(const {target} of bars)for(const part of target.children){
    part.textContent=part.dataset.share;
    range.selectNodeContents(part);
    if(part.scrollWidth>part.clientWidth||range.getBoundingClientRect().width+10>part.clientWidth)part.textContent="";
  }
});
function bar(data,rows,key,label){
  const box=make("div","load-bar"),head=make("div","load-bar-head"),track=make("div","load-track");
  const total=rows.reduce((n,r)=>n+(r.share[key]||0),0),known=rows.some(r=>r.share[key]!=null);
  const whole={cpu:data.measured?tr`about ${few(rows.reduce((n,r)=>n+r.cpu,0))} / ${data.threads} cores`:"",
    memory:data.memory?size(data.memory.used)+" / "+size(data.memory.total):"",graphics:"",
    video:data.video?video(data.video.used)+" / "+video(data.video.total):""}[key];
  const used=Math.min(100,Math.max(0,total)),free=used>=1&&used<99.5?100-Math.round(used):100-used;
  const words=known?[tr`${percent(used)} in use`,whole,tr`${percent(free)} free`].filter(Boolean).map(s=>s.replaceAll(" ","\u00a0")).join(" · "):
    key==="cpu"?tr`Still collecting. The first numbers come in about 20 seconds`:tr`Project usage unavailable. Figures not updated. Reload later.`;
  head.append(make("b","",label),make("span","",words));
  const parts=known?rows.filter(r=>r.share[key]>=.3):[];
  // More than the whole can only come from rounding.
  const scale=Math.max(100,total);
  for(const row of parts){
    const part=make("span","load-part"),fill=colour(row);
    part.dataset.share=percent(row.share[key]);
    part.style.width=100*row.share[key]/scale+"%";part.style.background=fill;part.style.color=ink(fill);
    part.title=[row.title,percent(row.share[key]),amount[key](row)].filter(Boolean).join(" · ");
    track.append(part);
  }
  track.setAttribute("role","img");
  track.setAttribute("aria-label",tr`${label}, ${[words,...parts.map(p=>p.title+" "+percent(p.share[key]))].join(tr`, `)}`);
  box.append(head,track);
  fit.observe(track);
  return box;
}

// One line for the last hour. All projects share a scale, so that heights can be compared.
function line(row,key,label,data,top){
  const values=row.hour[key],n=values.length,box=make("div","load-line"),caption=make("small","",label);
  const x=i=>2+i/(n-1)*116,y=v=>26-Math.min(1,v/top)*22;
  let path="",gap=true;
  values.forEach((v,i)=>{if(v==null){gap=true;return;}path+=(gap?"M":"L")+x(i).toFixed(1)+" "+y(v).toFixed(1);gap=false;});
  const seen=values.filter(v=>v!=null);
  if(!seen.length){box.append(caption,make("small","meta",tr`No records yet`));return box;}
  box.innerHTML=`<svg viewBox="0 0 120 30" preserveAspectRatio="none" role="img"><line x1="2" y1="26" x2="118" y2="26"/><path d="${path}"/><line class="cross" y1="2" y2="28" hidden/></svg>`;
  const svg=box.firstChild,cross=svg.querySelector(".cross");
  svg.setAttribute("aria-label",tr`${row.title} in the last hour, ${label}: lowest ${percent(Math.min(...seen))}, highest ${percent(Math.max(...seen))}`);
  svg.querySelector("path").style.stroke=colour(row);
  const rest=label+" · "+tr`peak ${percent(Math.max(...seen))}`;
  caption.textContent=rest;
  svg.onpointermove=e=>{
    const r=svg.getBoundingClientRect(),i=Math.max(0,Math.min(n-1,Math.round((e.clientX-r.left)/r.width*(n-1)))),at=new Date((Math.floor(data.at/60)-n+1+i)*60000);
    cross.removeAttribute("hidden");cross.setAttribute("x1",x(i));cross.setAttribute("x2",x(i));
    caption.textContent=formats.time.format(at)+" · "+percent(values[i]);
  };
  svg.onpointerleave=()=>{cross.setAttribute("hidden","");caption.textContent=rest;};
  box.append(caption);
  return box;
}

const work=p=>[p.cores>=.1?cores(p.cores):"",p.share>=1?tr`GPU ${percent(p.share)}`:"",p.video>=100?tr`GPU memory ${video(p.video)}`:"",
  p.cores<.1&&p.video<100&&p.memory>=GB?tr`memory ${size(p.memory)}`:""].filter(Boolean).join(tr`, `);
function project(row,data,tops,measures){
  const el=make("article","load-row"),name=make("h3");
  el.dataset.load=row.space||(row.key?"folder":"other");
  name.append(dot(row),row.title);
  el.append(name);
  for(const [key,label] of measures){
    const cell=make("p","load-value");
    cell.append(make("small","load-label",label),make("b","",percent(row.share[key])),make("small","",amount[key](row)));
    el.append(cell);
  }
  const lines=make("div","load-lines");
  lines.append(line(row,"cpu",tr`CPU`,data,tops.cpu));
  if(row.hour.graphics.some(v=>v>=1))lines.append(line(row,"graphics",tr`GPU`,data,tops.graphics));
  el.append(lines);
  const more=make("div","load-more"),programs=row.programs.map(p=>[say(p.name),work(p)]).filter(p=>p[1]);
  if(programs.length){
    const text=make("p");
    text.append(make("small","",tr`Mostly running: `),programs.map(p=>p[0]+" "+p[1]).join(tr`; `));
    more.append(text);
  }
  if(row.running||row.waiting){
    const text=make("p");
    text.append(make("small","",tr`Heavy jobs in the queue: `),[row.running?tr`${row.running} running`:"",row.waiting?tr`${row.waiting} waiting, the longest for ${span(data.at-row.oldest)}`:""].filter(Boolean).join(tr`, `));
    more.append(text);
  }
  if(row.small?.length)more.append(make("p","meta",tr`Also counts ${row.small.join(tr`, `)}, each under 1%`));
  if(more.childNodes.length)el.append(more);
  return el;
}

// ---- what may be stuck

const holds=(r,verb)=>{
  const text=[r.cores>=.1?cores(r.cores):"",r.video>=100?tr`GPU memory ${video(r.video)}`:"",r.memory>=GB/2?tr`memory ${size(r.memory)}`:""].filter(Boolean).join(tr`, `);
  return text&&tr`, ${verb}${english||/^\d/.test(text)?" ":""}${text}`;
};
export function told(r,now){
  const long=span(now-r.since),keeps=holds(r,tr`holding`)||tr`, using almost nothing`;
  const who=[r.title||tr`No project`,{wait:tr`Heavy job in the queue`,job:tr`Heavy job ${r.name}`,session:tr`Session ${r.name}`,helper:r.name||tr`Unnamed agent`}[r.what]||tr`Program ${r.name}`].join(" · ");
  if(r.state==="busy")return [who,({job:tr`Running for ${long}, longer than usual, but working`,session:tr`Nothing written for ${long}, but its program is working`}[r.what]||tr`Running for ${long} and working`)+holds(r,tr`using`)];
  return [who,{wait:tr`Waiting for ${long}, not its turn yet`,job:tr`Running for ${long}, almost idle for the last 10 minutes${keeps}`,session:tr`Has work, but no activity for ${long}${keeps}`,
    helper:tr`Has work, but no activity for ${long}`,silent:tr`Its session has been quiet for ${long}${keeps}`,left:tr`Its session is gone, but it still runs, for ${long}${keeps}`}[r.what]];
}
function stuck(data,propose){
  const box=make("div","load-stuck"),open=data.stuck.filter(r=>r.state==="stuck"),busy=data.stuck.filter(r=>r.state==="busy");
  if(data.sessions_ok===false)box.append(make("p","load-note",tr`Session check failed. Status unknown. Reload later.`));
  if(data.queue===false)box.append(make("p","load-note",tr`Queue check failed. Status unknown. Reload later.`));
  if(!data.stuck.length)return box;
  box.append(make("h3","",open.length?tr`May be stuck`:tr`Running long, but working`));
  for(const r of [...open,...busy]){
    const [who,what]=told(r,data.at),row=make("div","load-suspect"),words=make("p");
    row.dataset.state=r.state;
    words.append(make("b","",who),make("span","",what));
    row.append(make("span","pill",r.state==="busy"?tr`Busy`:tr`Quiet`),words);
    if(r.state==="stuck"){
      const button=make("button","soft",tr`Ask the controller to look`);
      button.type="button";button.dataset.key=[r.what,r.space,r.name,r.since].join("/");
      button.onclick=()=>propose(r.space||"host",tr`Please have a look: ${who}, ${what}. If it is still working, leave it alone. If it is really stuck, tell me first what you plan to do.`);
      row.append(button);
    }
    box.append(row);
  }
  return box;
}

export function draw(root,data,propose){
  const focus=root.contains(document.activeElement)?document.activeElement.dataset.key:"";
  const head=make("div","section-head"),rows=[...data.projects||[],...data.other?[{...data.other,title:say(data.other.title)}]:[]];
  head.append(make("h2","",tr`Who is using this computer`));
  if(!data.at){root.replaceChildren(head);root.insertAdjacentHTML("beforeend",empty(tr`Waiting for the first reading, about 20 seconds`));return;}
  head.insertAdjacentHTML("beforeend","<small>"+ago(data.at)+stale()+"</small>");
  root.dataset.until=sampled(data.at).until;root.toggleAttribute("data-old",isOld(sampled(data.at)));
  const card=make("div","load-card"),bars=make("div","load-bars"),legend=make("p","load-legend"),list=make("div","load-rows"),titles=make("div","load-row load-heads");
  const measures=data.video||data.graphics?allMeasures:allMeasures.slice(0,2);
  if(measures.length===2)list.className+=" load-cpu";
  for(const [key,label] of measures)bars.append(bar(data,rows,key,label));
  for(const row of rows){const item=make("span");item.append(dot(row),row.title);legend.append(item);}
  const free=make("span");free.append(make("i","load-dot load-free"),tr`Idle`);legend.append(free);
  for(const text of [tr`Project`,...measures.map(m=>m[1]),tr`Last hour`])titles.append(make("small","",text));
  const top=key=>Math.max(10,...rows.flatMap(r=>r.hour[key].filter(v=>v!=null)));
  const tops={cpu:top("cpu"),graphics:top("graphics")};
  list.append(titles,...rows.map(row=>project(row,data,tops,measures)));
  const note=make("p","load-note",measures.length===4?tr`Checked every ${data.every} seconds. GPU compute is the average of the last minute. This computer counts as ${data.threads} cores. Memory shared by several programs, temporary files in memory and what the system uses are under “Other”. “Short jobs” are small programs that finish quickly.`:
    tr`Checked every ${data.every} seconds. This computer counts as ${data.threads} cores. Memory shared by several programs, temporary files in memory and what the system uses are under “Other”. “Short jobs” are small programs that finish quickly.`);
  card.append(bars,legend);
  root.replaceChildren(head,card,list,stuck(data,propose),note);
  if(focus)[...root.querySelectorAll("[data-key]")].find(b=>b.dataset.key===focus)?.focus({preventScroll:true});
}

// Refreshes itself while the page is open and seen.
export async function loadPanel(propose){
  const root=make("section","load");
  let sent=0,received=0;
  const read=async()=>{
    const turn=++sent,data=await api("load");
    if(turn<received)return;
    received=turn;
    draw(root,data,propose);
  };
  try{await read();}catch(error){root.innerHTML=('<div class="section-head"><h2>'+tr`Who is using this computer`+"</h2></div>"+empty(error.message||tr`Data unavailable. Content not updated. Reload later.`));}
  const timer=setInterval(()=>{
    // Also when the owner left before the first turn: the page would stay in memory for good.
    if(!root.isConnected)return clearInterval(timer);
    if(!document.hidden)read().catch(()=>{/* The last reading stays, with its age. */});
  },20000);
  return root;
}
