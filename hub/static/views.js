import {serverNow} from "./clock.js";
import {many,say,tr} from "./lang.js";
import {holds,sampled,stale,esc,empty,chibi,when,source,ago,bytes,section,grid,card,pill,statePill,opt,table,hubLink,api,notice} from "./ui.js";
import {formDraft} from "./drafts.js";
import {toRead} from "./shown.js";

const fields={purpose:tr`Purpose`,benefit:tr`Expected benefit`,scope:tr`Scope`,budget:tr`Budget`,fallback:tr`Alternative`,owner_need:tr`What the owner needs to decide`};
const requestStates=["Open","Under review","Closed"];
const val=(v,unit="")=>v==null?tr`unknown`:esc(v)+unit;
const labelValue=(k,v)=>'<p><span class="meta">'+esc(k)+'</span>&emsp;'+v+'</p>';
const stack=rows=>'<div class="stack">'+rows.join("")+'</div>';
const projectLink=p=>'<a href="#projects/'+encodeURIComponent(p.name)+'">'+esc(p.title)+'</a>';
const git=g=>esc([say(g.state),g.branch,g.subject].filter(Boolean).join(" · "))+(g.dirty!=null?" · "+tr`${g.dirty} ${many(g.dirty,"change","changes")}`:'');
function size(p){
  const sample=p.size,attempt=p.size_attempt;
  const latest=sample?bytes(sample.bytes)+' · '+source(sample.at):tr`no reading`;
  return latest+(attempt && attempt.state!=="Collected"?' · '+esc(say(attempt.state))+' '+source(attempt.attempt_at):'');
}
export function requests(data){
  const rows=data.requests.map(r=>card('<div class="row"><h3>'+toRead(r.purpose,"host")+"</h3>"+pill(r.status)+"</div>"+Object.entries(fields).slice(1).map(([k,label])=>labelValue(label,toRead(r[k],"host"))).join("")+'<div class="row">'+source(r.updated)+"<label>"+tr`Status`+'<select data-request="'+r.id+'" data-seen="'+esc(r.status)+'">'+requestStates.map(s=>opt(s,say(s),s===r.status)).join("")+"</select></label></div>"));
  const form='<details class="panel" id="request-panel"><summary>'+tr`Submit a resource request`+'</summary><form class="form-grid" id="request-form">'+Object.entries(fields).map(([k,label])=>'<label>'+label+'<input name="'+k+'" required maxlength="3000"></label>').join("")+'<div class="wide row"><small>'+tr`A request is only for the owner to consider. Spending needs its own approval.`+'</small><button class="primary">'+tr`Submit request`+"</button></div></form></details>";
  return section(tr`Resource requests`,stack([rows.length?grid(rows):empty(tr`No resource requests`),form]));
}
export function wireRequests(reload){
  const form=document.querySelector("#request-form"),kept=formDraft(form,"request");
  if(kept.found)form.closest("details").open=true;
  form.onsubmit=async e=>{
    e.preventDefault(); const btn=form.querySelector("button");btn.disabled=true;
    const key=kept.creationKey(),sent=kept.snapshot();
    try{
      await api("requests","POST",{...Object.fromEntries(new FormData(form)),key});
      if(kept.snapshot()===sent){
        kept.sent();form.reset();form.closest("details").open=false;
        await reload();
      }else btn.disabled=false;
      notice(tr`Resource request submitted`);
    }
    catch(err){notice(err.message);btn.disabled=false;}
  };
  document.querySelectorAll("[data-request]").forEach(s=>s.onchange=async()=>{
    const page=location.hash;
    s.disabled=true;
    try{
      await api("requests/"+s.dataset.request,"PATCH",{status:s.value,seen:s.dataset.seen});
      s.dataset.seen=s.value;
      await reload();
    }catch(err){
      s.value=s.dataset.seen;
      s.disabled=false;
      if(err.status===409)await reload();
      if(location.hash===page)notice(err.message);
    }
  });
}
const metric=(name,value,at,limit)=>card('<small>'+esc(name)+'</small><div '+holds(sampled(at,limit))+'><div class="metric">'+value+'</div>'+ago(at)+stale()+'</div>');
const detail=(name,value,at,limit)=>'<div><dt>'+esc(name)+'</dt><dd '+holds(sampled(at,limit))+'>'+value+'</dd>'+ago(at)+'</div>';
const portion=(used,total)=>{
  if(used==null||total==null)return tr`unknown`;
  const [n,unit]=bytes(used).split(" "),all=bytes(total);
  return (all.endsWith(" "+unit)?n:n+" "+unit)+"<span> / "+all+"</span>";
};
function chart(series,key,label,unit){
  const samples=series.filter(r=>r[key]!=null);
  if(!samples.length)return card('<h3>'+esc(label)+'</h3>'+empty(tr`No data for a chart`));
  const end=series[series.length-1].at,start=end-86400;
  const values=samples.map(s=>s[key]),lo=Math.min(...values),hi=Math.max(...values);
  const x=at=>37+(at-start)/86400*275, y=v=>hi===lo?55:89-(v-lo)/(hi-lo)*65;
  let last=-Infinity, path="";
  for(const r of samples){path+=(r.at-last>600?"M":"L")+x(r.at).toFixed(2)+" "+y(r[key]).toFixed(2)+" "; last=r.at;}
  const t=samples[samples.length-1];
  return card("<h3>"+esc(label)+" <small>"+esc(unit)+'</small></h3><svg class="chart" viewBox="0 0 320 112" role="img" aria-label="'+esc(label)+'"><line x1="37" y1="89" x2="312" y2="89"/><text x="1" y="24">'+hi.toFixed(1)+'</text><text x="1" y="90">'+lo.toFixed(1)+'</text><path d="'+path+'"/><circle cx="'+x(t.at)+'" cy="'+y(t[key])+'" r="2.6"/><text x="37" y="108">'+tr`−24 hours`+'</text><text x="312" y="108" text-anchor="end">'+tr`latest`+"</text></svg>"+source(t.at));
}
// What this system lacks, see LACKS in hub/machine.py. There a sentence stands in place of the empty numbers.
const lacking=(data,key)=>card("<p>"+esc(say(data.lacks[key]))+"</p>");
export function server(data){
  if(data.lacks?.numbers)return section(tr`What Windows does not have yet`,card(Object.values(data.lacks).map(text=>"<p>"+esc(say(text))+"</p>").join("")));
  if(!data.hardware)return empty(tr`Waiting for the first hardware reading`,"empty_data");
  const h=data.hardware,m=h.monitor.latest||{},sensors=h.sensors||[],boot=h.boots.find(r=>r.kind==="reboot"),mem=h.mem;
  // Without a file of readings only what can be read right now is shown.
  const watched=h.monitor.set!==false;
  const mib=n=>n==null?null:n*1048576;
  // Keep a missing reading visible if the monitor has seen it today.
  const available=key=>m[key]!=null||(h.monitor.history||[]).some(row=>row[key]!=null);
  const seen=(key,row)=>watched&&available(key)?[row]:[];
  const cards=[...seen("cpu_temp_c",metric(tr`CPU temperature`,val(m.cpu_temp_c," °C"),m.at,60)),...seen("gpu_temp_c",metric(tr`GPU temperature`,val(m.gpu_temp_c," °C"),m.at,60)),
    ...seen("cpu_util_pct",metric(tr`CPU load`,val(m.cpu_util_pct,"%"),m.at,60)),...seen("gpu_util_pct",metric(tr`GPU load`,val(m.gpu_util_pct,"%"),m.at,60)),
    metric(tr`Memory used`,portion(mem.MemAvailable==null?null:mem.MemTotal-mem.MemAvailable,mem.MemTotal),h.at),
    ...seen("gpu_mem_mib",metric(tr`GPU memory used`,h.gpus.length===1?portion(mib(m.gpu_mem_mib),mib(h.gpus[0].memory)):val(m.gpu_mem_mib," MiB"),m.at,60)),
    metric(tr`Load, 1 minute`,val(h.load),h.at),...seen("gpu_power_w",metric(tr`GPU power`,val(m.gpu_power_w," W"),m.at,60))];
  // Which sensors there are, and what they are called, comes from the settings or from the computer itself.
  const turns=" "+tr`rpm`,sensor=s=>detail(say(s.label),val(s.value,s.unit==="rpm"?turns:" "+s.unit),s.at),fan=s=>s.unit==="rpm";
  const details=[...sensors.filter(s=>!fan(s)).map(sensor),...seen("gpu_fan_pct",detail(tr`GPU fan`,val(m.gpu_fan_pct,"%"),m.at,60)),...sensors.filter(fan).map(sensor),
    detail(tr`Uptime`,h.uptime==null?tr`unknown`:tr`${(h.uptime/3600).toFixed(1)} h`,h.at),
    detail(tr`Last start`,boot?esc(when(boot.at)):h.uptime!=null?esc(when(h.at-h.uptime)):tr`unknown`,h.at)];
  for(const g of h.gpus) details.push(detail(g.name+" · "+tr`power limit`,val(g.limit," W"),h.at),detail(tr`Driver / GPU memory`,esc(g.driver)+" / "+val(g.memory," MiB"),h.at));
  const units=table([tr`Services`,tr`Scope`,tr`Status`,tr`Read`],data.services.map(s=>[esc(s.unit),s.scope==="system"?tr`System`:tr`User`,esc(say(s.state)),source(s.at)]),tr`No data about services`);
  const q=data.queues.map(q=>card('<div class="row"><h3>'+esc(q.name)+'</h3>'+pill(q.state)+'</div>'+
    (q.running!=null?labelValue(tr`Running / waiting`,q.running+" / "+q.pending):"")+source(q.at)));
  const s=data.spool;
  if(s.set!==false)q.push(card("<h3>"+esc(say(s.name)||tr`Render queue`)+"</h3>"+labelValue(tr`Waiting / running / failed`,[s.incoming,s.running,s.failed].map(v=>val(v)).join(" / "))+source(s.at)+labelValue(tr`Heartbeat`,source(s.heartbeat))+labelValue(tr`Heartbeat file updated`,source(s.heartbeat_mtime))));
  const charts=[["cpu_temp_c",tr`CPU temperature`,"°C"],["gpu_temp_c",tr`GPU temperature`,"°C"],["cpu_util_pct",tr`CPU load`,"%"],
    ["gpu_util_pct",tr`GPU load`,"%"],["gpu_power_w",tr`GPU power`,"W"],["gpu_mem_mib",tr`GPU memory`,"MiB"],["gpu_fan_pct",tr`GPU fan`,"%"],
    ...sensors.filter(s=>s.chart).map(s=>[s.chart,say(s.label),fan(s)?tr`rpm`:s.unit]),["load1",tr`Load, 1 minute`,""]].filter(([key])=>available(key));
  return section(tr`Live readings`,'<div class="grid readings">'+cards.join("")+'</div><dl class="reading-details">'+details.join("")+'</dl>'+(watched&&!h.gpus.length&&charts.some(([key])=>key.startsWith("gpu_"))?empty(tr`No GPU model or power limit`):""),!watched?"":"<span "+holds(sampled(m.at,60))+'><span class="current">'+pill(tr`Monitoring works`)+'</span><span class="stale pill gold">'+tr`Monitoring data missing or out of date`+"</span></span>")+
    (watched&&charts.length?section(tr`Last 24 hours`,grid(charts.map(args=>chart(h.monitor.history||[],...args)))):"")+
    section(tr`Services`,units+(data.user_units_ok?"":empty(tr`The user services in use cannot be read`)))+(q.length?section(tr`Task queues`,grid(q)):"")+
    section(tr`Starts and shutdowns`,table([tr`Event`,tr`Time`,tr`Evidence`],h.boots.map(r=>[r.kind==="reboot"?tr`Start`:tr`Shutdown`,source(r.at),r.unclean?pill(tr`power loss`):"—"]),tr`No starts or shutdowns recorded`));
}
function procTable(rows){
  return table([tr`Processes`,"PID",tr`Folder`,tr`Remote control`,tr`Started / read`],rows.map(r=>[esc(say(r.kind)),esc(r.pid),esc(r.cwd)||tr`unknown`,
    r.remote==null?tr`not set`:esc(r.remote)||tr`on`,source(r.start)+"<br>"+source(r.at)]),tr`No running agents found`);
}
function projectDetail(p,opened){
  return '<details class="panel" '+(opened?"open":"")+'><summary>'+esc(p.title)+'&emsp;'+statePill(p,p.state_at,p.activity_limit)+'</summary>'+
    '<p>'+esc(p.path)+'</p><p>'+esc(p.note)+'</p>'+hubLink(p.hub_url)+
    labelValue(tr`State seen`,source(p.state_at))+labelValue(tr`Last active`,source(p.activity))+
    section(tr`Agent processes`,p.proc_ok===false?empty(tr`Cannot be read right now`):procTable(p.processes))+section(tr`tmux panes`,table([tr`Session`,tr`Pane`,tr`Folder`,"PID",tr`Agent state`,tr`Read`],
      p.panes.map(t=>[esc(t.session),esc(t.pane),esc(t.cwd),esc(t.pid),statePill(t,t.at,p.activity_limit),source(t.at)]),p.panes_ok===false?tr`Cannot be read right now`:tr`No tmux panes`))+
    section(tr`User services of the project`,table([tr`Services`,tr`Main process`,tr`Agent state`,tr`Agent PIDs`,tr`Read`],
      p.units.map(u=>[esc(u.name),val(u.pid),statePill(u,u.at,p.activity_limit),esc(u.agent_pids.join(tr`, `)||"—"),source(u.at)]),tr`No user services for this project`))+
    section(tr`Session records`,labelValue(tr`Claude sessions`,val(p.claude.count)+" · "+tr`counted ${source(p.at)}`+" · "+tr`last active ${source(p.claude.latest)}`)+
      labelValue(tr`Codex sessions`,val(p.codex.count)+" · "+tr`counted ${source(p.at)}`+" · "+tr`last active ${source(p.codex.latest)}`)+
      labelValue(tr`Gemini sessions`,val(p.gemini?.count)+" · "+tr`counted ${source(p.at)}`+" · "+tr`last active ${source(p.gemini?.latest)}`)+
      table([tr`Latest sessions`,tr`Session id`,tr`Created`,tr`Update`],p.codex.threads.map(t=>[esc(t.title||tr`Untitled`)+(t.archived?tr` (archived)`:""),esc(t.id),source(t.created),source(t.at)]),p.codex.count==null?tr`Cannot be read right now`:tr`No Codex sessions`))+
    section(tr`Repository and storage`,labelValue("Git",git(p.git)+" · "+source(p.git.at))+
      (p.git.commit?labelValue(tr`Last commit`,source(p.git.commit)):"")+(p.storage_visible?labelValue(tr`Project size`,size(p)):""))+'</details>';
}
const cores=cpu=>cpu==null?tr`sampling`:tr`${(cpu/100).toFixed(cpu<1000?2:1)} ${many((cpu/100).toFixed(cpu<1000?2:1),"core","cores")}`;
function procLine(x){
  const bits=[x.cpu==null?null:cores(x.cpu),x.rss?bytes(x.rss):null,x.gpu?tr`GPU memory ${x.gpu} MiB`:null].filter(Boolean);
  return esc(x.name)+' <small class="meta">'+bits.join(" · ")+'</small>';
}
function resourceUse(data){
  const r=data.resources;
  if(!r)return section(tr`Resources in use`,empty(tr`Waiting for the first resource reading`));
  const threads=r.threads||1,byName=new Map(data.projects.map(p=>[p.name,p])),busy=[],idle=[];
  for(const [name,u] of Object.entries(r.projects)){
    const p=byName.get(name)||{name,title:name};
    (u.count||u.gpu?busy:idle).push({p,u});
  }
  busy.sort((a,b)=>(b.u.cpu??0)-(a.u.cpu??0)||b.u.gpu-a.u.gpu||b.u.rss-a.u.rss);
  const gpu=data.hardware?.gpus?.length||busy.some(({u})=>u.gpu);
  const rows=busy.map(({p,u})=>[projectLink(p),
    cores(u.cpu)+(u.cpu==null?'':'<br><progress class="load" aria-label="'+tr`Share of all threads`+'" max="'+(threads*100)+'" value="'+u.cpu+'"></progress>'),
    bytes(u.rss),...(gpu?[u.gpu?esc(u.gpu)+" MiB":"—"]:[]),esc(u.count),
    p.storage_visible&&p.size?bytes(p.size.bytes)+'<br><small>'+source(p.size.at)+'</small>':"—",
    u.top.slice(0,3).map(procLine).join("<br>")||"—"]);
  const sum=k=>busy.reduce((n,{u})=>n+(u[k]||0),0),sampling=busy.some(({u})=>u.cpu==null);
  const total="<small>"+tr`Total ${sampling?tr`CPU sampling`:tr`${cores(sum("cpu"))} / ${threads} threads`}`+" · "+tr`memory ${bytes(sum("rss"))}`+(gpu?" · "+tr`GPU memory ${sum("gpu")} MiB`:"")+" · "+source(r.at)+"</small>";
  const rest=idle.length?'<p class="meta">'+tr`No processes: ${idle.map(({p})=>projectLink(p)).join(tr`, `)}`+"</p>":"";
  return section(tr`Resources in use`,(table([tr`Project`,"CPU",tr`Memory`,...(gpu?[tr`GPU memory`]:[]),tr`Processes`,tr`Disk`,tr`Main processes`],rows,tr`No project has running processes`,"stacked")+rest)+"<p><small>"+tr`CPU is the average between two readings, and 1 core is one thread at full load. Processes are assigned to projects by working folder, container and session. Memory leaves out what several programs share. Disk use is counted in the background and can be a few hours old.`+"</small></p>",total);
}
const STALE=86400;
function staleSessions(data){
  const now=serverNow()/1000,rows=[];
  for(const p of data.projects){
    const inPane=new Set();
    for(const t of p.panes){
      if(t.agent===false)continue;
      const procs=p.processes.filter(x=>(t.agent_pids||[]).includes(x.pid));
      procs.forEach(x=>inPane.add(x.pid));
      if(t.output_at==null||now-t.output_at<STALE)continue;
      rows.push({at:t.output_at,cells:[projectLink(p),esc(procs.map(x=>say(x.kind)).join(" + ")||"Agent"),
        'tmux <b>'+esc(t.session)+'</b>'+(procs.some(x=>x.remote)?"<br><small>"+tr`Remote control ${esc(procs.map(x=>x.remote).filter(Boolean).join(tr`, `))}`+"</small>":''),
        esc((t.agent_pids||[]).join(tr`, `)||t.pid),source(t.output_at)+"<br><small>"+tr`last output`+"</small>"]});
    }
    for(const x of p.processes){
      if(inPane.has(x.pid)||x.start==null||now-x.start<STALE)continue;
      rows.push({at:x.start,cells:[projectLink(p),esc(say(x.kind)),tr`Background process (not in tmux)${x.remote?"<br><small>"+tr`Remote control ${esc(x.remote)}`+"</small>":''}`,esc(x.pid),source(x.start)+"<br><small>"+tr`start time, activity unknown`+"</small>"]});
    }
  }
  for(const x of data.unmatched){
    if(x.start==null||now-x.start<STALE)continue;
    rows.push({at:x.start,cells:['<span class="meta">'+tr`No project`+"</span>",esc(say(x.kind)),tr`Background process`+"<br><small>"+(esc(x.cwd)||tr`folder unknown`)+"</small>",esc(x.pid),source(x.start)+"<br><small>"+tr`start time, activity unknown`+"</small>"]});
  }
  rows.sort((a,b)=>a.at-b.at);
  return section(tr`Sessions idle for a long time`,table([tr`Project`,"Agent",tr`Session`,"PID",tr`Time`],rows.map(r=>r.cells),tr`No session has been idle for over 24 hours`,"stacked"),
    "<small>"+tr`Agent sessions without output for over 24 hours. To clean one up, just tell the controller.`+"</small>");
}
export function projects(data,selected){
  if(data.lacks?.processes)return {html:lacking(data,"processes")};
  const chosen=data.projects.find(p=>p.name===selected);
  const detail=chosen?'<p><a href="#projects">'+tr`← Hide details`+"</a></p>"+projectDetail(chosen,true).replace('<details class="panel" open>','<details class="panel detail" open id="detail">'):"";
  const unmatched=data.unmatched.length?'<details class="panel"><summary>'+tr`Sessions without a project (${data.unmatched.length})`+"</summary>"+procTable(data.unmatched)+"</details>":"";
  return {html:detail+resourceUse(data)+staleSessions(data)+unmatched,wire:()=>{
    if(chosen)document.querySelector("#detail")?.scrollIntoView({block:"start"});
  }};
}
const byGrowth=(a,b)=>(b.day??-Infinity)-(a.day??-Infinity)||(b.week??-Infinity)-(a.week??-Infinity)||
  (b.daily??-Infinity)-(a.daily??-Infinity)||b.bytes-a.bytes;
const change=(n,empty=tr`Missing day`)=>n==null?empty:(n>0?"+":"")+bytes(n);
function diskCard(d){
  const parts=[...(d.parts||[])].sort(byGrowth);
  const colors=["#438dd4","#299c79","#aa78cf","#de8f40","#cb5478","#499ca8"];
  const daily=n=>labelValue(tr`Daily growth`,bytes(n)+(d.rate_at?" · "+source(d.rate_at):""));
  const scale=d.total?100/d.total:0;
  let offset=0;
  const band=(width,color)=>'<rect x="'+offset+'" width="'+width+'" height="12" fill="'+color+'"/>';
  let bar=band(100,"#8699ac40")+band((d.used||0)*scale,"#8699ac");
  const list=parts.map((p,i)=>{
    const color=colors[i%colors.length],width=Math.max(0,Math.min(p.bytes*scale,d.used*scale-offset));
    bar+=band(width,color);
    offset+=width;
    const dot='<svg width="12" height="12" aria-hidden="true"><rect width="12" height="12" fill="'+color+'"/></svg>';
    return '<details><summary>'+dot+' '+esc(p.name)+' · '+bytes(p.bytes)+' · '+tr`Daily growth`+' '+bytes(p.daily)+' · '+source(p.at)+'</summary>'+
      table([tr`Folder`,tr`Size`,tr`Since yesterday`,tr`In seven days`],[p,...(p.changes||p.folders)].map(f=>
        [esc(f.name),bytes(f.bytes),...["day","week"].map(k=>change(f[k],f===p?undefined:"—"))]),"","stacked")+'</details>';
  }).join("");
  const rest=d.used-parts.reduce((n,p)=>n+p.bytes,0);
  return card('<h3>'+esc(d.path)+'</h3><div class="metric">'+val(d.pct===100&&d.free>0?">99":d.pct,"%")+'</div>'+
    (d.total?'<svg width="100%" height="12" viewBox="0 0 100 12" preserveAspectRatio="none" role="img" aria-label="'+tr`Disk use`+'">'+bar+'</svg>':'')+
    labelValue(tr`Used / free`,bytes(d.used)+" / "+bytes(d.free))+daily(d.daily)+
    labelValue(tr`Days left`,d.days==null?"—":d.days.toFixed(1))+
    (d.mount?labelValue(tr`Mounted at`,esc(d.mount)):"")+source(d.at)+list+
    (d.total?labelValue(tr`Other used space`,rest>=0?bytes(rest):tr`Samples differ in age. Projects add up to more than the space used.`):""));
}
export function storage(data){
  if(data.lacks?.storage)return lacking(data,"storage");
  if(!data.storage)return empty(tr`Waiting for the first storage reading`,"empty_data");
  const st=data.storage;
  const disks=st.disks.map(diskCard);
  const gains=new Map();
  for(const d of st.disks)for(const p of d.parts||[]){
    if(p.day!=null)gains.set(p.name,Math.max(p.day,gains.get(p.name)??-Infinity));
  }
  const ps=data.projects.filter(p=>p.storage_visible).sort((a,b)=>(gains.get(b.name)??-Infinity)-(gains.get(a.name)??-Infinity)||
    (b.size?.bytes||0)-(a.size?.bytes||0)).map(p=>{
    const s=p.size,folders=[];
    const sizes=st.disks.map(d=>{
      const part=d.parts?.find(row=>row.name===p.name),sample=part||(d.path==="/"?s:null);
      for(const f of part?.changes||sample?.folders||[])folders.push({...f,path:d.path});
      const amount=d.path==="/"?size({...p,size:sample}):sample?bytes(sample.bytes)+" · "+source(sample.at):tr`no reading`;
      return labelValue(d.path,amount+(part?" · "+tr`Daily growth`+" "+bytes(part.daily)+
        "<br>"+tr`Since yesterday`+" "+change(part.day)+" · "+tr`In seven days`+" "+change(part.week):""));
    });
    return card('<h3>'+projectLink(p)+'</h3>'+sizes.join("")+
      table([tr`Folder`,tr`Size`,tr`Since yesterday`,tr`In seven days`],folders.sort(byGrowth).slice(0,3).map(f=>
        [esc(f.path+" · "+f.name),bytes(f.bytes),change(f.day,"—"),change(f.week,"—")]),tr`No folders to show`,"stacked"));
  });
  const full=st.disks.some(d=>d.warning||d.pct>=85);
  return section(tr`Disk space`,grid(disks),chibi("whale",full?"full":"idle",full?tr`A disk is almost full`:!st.disks.length||st.disks.some(d=>d.pct==null)?tr`unknown`:tr`Storage is fine`,false))+section(tr`Drives and partitions`,table([tr`Device`,tr`Model`,tr`Capacity`,tr`Read`],st.devices.map(d=>[esc(d.name),esc(d.model)||tr`unknown`,bytes(d.size),source(st.at)]),tr`No data about drives and partitions`,"stacked"))+
    section(tr`Project size`,ps.length?grid(ps):empty(tr`No projects`));
}
