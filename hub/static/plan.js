import {formats,say,tr} from "./lang.js";
import {esc,empty,chibi,source,section,card,pill,opt,table,api,notice,statuses,priorities} from "./ui.js";

const prefs={layout:"board",query:"",status:"",project:"",priority:"",archived:false};
const link=p=>'<a href="#plan/'+p.id+'">'+esc(p.title)+'</a>';
const selectOptions=(values,current)=>values.map(v=>opt(v,say(v),v===current)).join("");
function context(p){
  return '<p class="meta">'+[p.project,say(p.priority),p.target&&(tr`Target ${p.target}`),p.tags.join(" · ")].filter(Boolean).map(esc).join(" / ")+'</p>'+
    (p.checklist[1]?"<p>"+tr`Checklist ${p.checklist.join(" / ")}`+"</p>":'')+source(p.updated);
}
function matches(p){
  const text=[p.title,p.project,...p.tags].join(" ").toLowerCase();
  return Boolean(p.archived)===prefs.archived && (!prefs.status||p.status===prefs.status) &&
    (!prefs.priority||p.priority===prefs.priority) && (!prefs.project||p.project===prefs.project) && text.includes(prefs.query.trim().toLowerCase());
}
function planRows(data){
  const items=data.plans.filter(matches);
  if(!data.plans.length&&!prefs.archived)return empty(tr`No plans yet. Write down the first thing you want to do`,"empty_plan");
  if(prefs.layout==="list"||prefs.archived){
    return table([tr`Plan`,tr`Status`,tr`Priority`,tr`Project`,tr`Target date`,tr`Checklist`,tr`Updated`],items.map(p=>[link(p),pill(p.status),esc(say(p.priority)),
      esc(p.project)||"—",esc(p.target)||"—",p.checklist[1]?p.checklist.join(" / "):"—",source(p.updated)]),tr`No matching plans`);
  }
  return '<div class="board">'+statuses.map(status=>{
    const cards=items.filter(p=>p.status===status).map(p=>card((link(p)+context(p))+'<form class="toolbar" data-move="'+p.id+'"><label>'+tr`Move to`+'<select name="status">'+selectOptions(statuses,p.status)+"</select></label><button>"+tr`Move`+"</button></form>"));
    return '<div class="column"><h3>'+say(status)+'</h3><div class="stack">'+(cards.join("")||empty(tr`No plans`))+'</div></div>';
  }).join("")+'</div>';
}
let intent=null;
function createKey(){
  if(crypto.randomUUID)return crypto.randomUUID();
  return Array.from(crypto.getRandomValues(new Uint8Array(16)),v=>v.toString(16).padStart(2,"0")).join("");
}
export function planList(data,reload){
  const projects=[...new Set([...data.projects.map(p=>p.name),...data.plans.map(p=>p.project).filter(Boolean)])];
  const filter=(key,label,values)=>'<label>'+label+'<select data-filter="'+key+'">'+opt("",tr`All`)+selectOptions(values,prefs[key])+'</select></label>';
  const html='<div class="plan-head">'+chibi("whale","plan",tr`Write down what you want to do`,false)+'<form class="toolbar" id="new-plan"><label>'+tr`Title of the new plan`+'<input name="title" required maxlength="300"></label><button class="primary">'+tr`Create plan`+'</button></form></div><div class="toolbar"><button data-mode="board" aria-pressed="'+(prefs.layout==="board")+'">'+tr`Board`+'</button><button data-mode="list" aria-pressed="'+(prefs.layout==="list")+'">'+tr`List`+'</button><button id="archive-filter" aria-pressed="'+prefs.archived+'">'+tr`Archive`+'</button></div><div class="toolbar"><label>'+tr`Search`+'<input id="plan-search" type="search" value="'+esc(prefs.query)+'" placeholder="'+tr`Title, project or tag`+'"></label>'+filter("status",tr`Status`,statuses)+filter("priority",tr`Priority`,priorities)+filter("project",tr`Project`,projects)+'</div><div id="plan-results">'+planRows(data)+"</div>";
  return {html,wire:()=>{
    const draw=()=>{
      document.querySelector("#plan-results").innerHTML=planRows(data);
      document.querySelectorAll("[data-move]").forEach(form=>form.onsubmit=async e=>{
        e.preventDefault();
        const item=data.plans.find(p=>p.id===Number(form.dataset.move));
        const status=form.elements.status.value;
        if(status===item.status)return;
        form.inert=true;
        try{await api("plans/"+item.id,"PATCH",{fields:{status},version:item.version});await reload();}
        catch(err){notice(err.message);form.inert=false;}
      });
    };
    document.querySelector("#plan-search").oninput=e=>{prefs.query=e.target.value;draw();};
    document.querySelectorAll("[data-filter]").forEach(s=>s.onchange=()=>{prefs[s.dataset.filter]=s.value;draw();});
    document.querySelectorAll("[data-mode]").forEach(b=>b.onclick=()=>{
      prefs.layout=b.dataset.mode;
      document.querySelectorAll("[data-mode]").forEach(other=>other.setAttribute("aria-pressed",String(prefs.layout===other.dataset.mode)));draw();
    });
    document.querySelector("#archive-filter").onclick=e=>{prefs.archived=!prefs.archived;e.target.setAttribute("aria-pressed",String(prefs.archived));draw();};
    document.querySelector("#new-plan").onsubmit=async e=>{
      e.preventDefault();const f=e.target,title=f.elements.title.value;
      if(!intent||intent.title!==title)intent={title,key:createKey()};
      const b=f.querySelector("button");b.disabled=true;
      try{const p=await api("plans","POST",{key:intent.key,fields:{title}});intent=null;location.hash="plan/"+p.id;}
      catch(err){notice(err.message);b.disabled=false;}
    };
    draw();
  }};
}
const labels={title:tr`Title`,body:tr`Text`,status:tr`Status`,project:tr`Project`,priority:tr`Priority`,target:tr`Target date`,tags:tr`Tags`,archived:tr`Archived`};
function history(rows){
  return rows.map(r=>{
    const details=Object.entries(labels).filter(([k])=>JSON.stringify(r.before?.[k])!==JSON.stringify(r.after[k])).map(([k,label])=>{
      const show=v=>k==="archived"?(v?tr`Archived`:tr`In use`):Array.isArray(v)?v.join(tr`, `):["status","priority"].includes(k)?say(v):String(v??"");
      return "<p><b>"+label+"</b></p>"+(r.before?"<small>"+tr`Before`+"</small><pre>"+esc(show(r.before[k]))+"</pre>":'')+"<small>"+tr`After`+"</small><pre>"+esc(show(r.after[k]))+"</pre>";
    }).join("");
    return "<details><summary>"+tr`Version ${r.version}`+" · "+esc(r.actor)+" · "+source(r.at)+"</summary>"+details+"</details>";
  }).join("")||empty(tr`No changes yet`);
}
export function planEditor(p,data){
  const field=(key,type="text",attrs="")=>'<label>'+labels[key]+'<input name="'+key+'" type="'+type+'" value="'+esc(p[key])+'" '+attrs+'></label>';
  const select=(key,choices)=>'<label>'+labels[key]+'<select name="'+key+'">'+selectOptions(choices,p[key])+'</select></label>';
  const html='<div class="row"><a href="#plan">'+tr`← All plans`+"</a><span>"+source(p.updated)+'</span></div><form class="editor" id="editor">'+field("title","text",'required maxlength="300"')+'<div class="form-grid">'+select("status",statuses)+select("priority",priorities)+field("project","text",'maxlength="300" list="project-names"')+'<datalist id="project-names">'+data.projects.map(x=>opt(x.name)).join("")+"</datalist>"+field("target","date")+"<label>"+tr`Tags (separated by commas)`+'<input name="tags" value="'+esc(p.tags.join(", "))+'"></label></div><label>'+tr`Text`+' · Markdown<textarea name="body" maxlength="100000">'+esc(p.body)+'</textarea></label><div class="toolbar"><button class="primary" type="submit">'+tr`Save now`+'</button><span role="status" id="save-state"></span><button type="button" id="reread" hidden>'+tr`Discard my changes and reload`+"</button></div></form>"+section(tr`Preview`,'<div class="markdown card" id="preview">'+(p.html||empty(tr`No text yet`))+'</div><small id="check-progress">'+tr`Checklist ${p.checklist.join(" / ")}`+"</small>")+section(tr`History`,'<div id="history" class="stack">'+history(p.history)+'</div>')+'<button id="archive">'+(p.archived?tr`Restore plan`:tr`Move to archive`)+"</button>";
  let timer,flight,blocked=false,dirty=false,version=p.version,form,note;
  const read=()=>{
    const values=Object.fromEntries(new FormData(form));
    values.tags=values.tags.split(/[,\uff0c]/).map(s=>s.trim()).filter(Boolean);
    return values;
  };
  async function saveLoop(){
    clearTimeout(timer);
    while(dirty && !blocked){
      if(!form.reportValidity()){
        note.textContent=tr`Please fill in what is missing`;document.querySelector("#reread").hidden=false;return false;
      }
      const fields=read();
      dirty=false;note.textContent=tr`Saving…`;
      try{
        const result=await api("plans/"+p.id,"PATCH",{version,fields});
        version=result.version;
        const detail=await api("plans/"+p.id);
        if(detail.version!==version){const e=new Error(tr`It was changed somewhere else`);e.status=409;throw e;}
        document.querySelector("#preview").innerHTML=detail.html||empty(tr`No text yet`);
        document.querySelector("#history").innerHTML=history(detail.history);
        document.querySelector("#check-progress").textContent=tr`Checklist ${detail.checklist.join(" / ")}`;
        note.textContent=(tr`Saved`+" · "+formats.clock.format(detail.updated*1000));
      }catch(err){
        dirty=true;blocked=err.status===409;note.textContent=err.message;
        document.querySelector("#reread").hidden=false;return false;
      }
    }
    return !blocked;
  }
  function flush(){
    if(!flight)flight=saveLoop().finally(()=>{flight=null;});
    return flight;
  }
  return {html,flush,pending:()=>dirty||!!flight,wire:()=>{
    form=document.querySelector("#editor");note=document.querySelector("#save-state");note.textContent=tr`Version ${version}`;
    form.oninput=()=>{dirty=true;if(blocked)return;note.textContent=tr`Waiting to save…`;clearTimeout(timer);timer=setTimeout(flush,650);};
    form.onsubmit=e=>{e.preventDefault();flush();};
    document.querySelector("#reread").onclick=()=>{dirty=false;blocked=false;location.reload();};
    document.querySelector("#archive").onclick=async e=>{
      const b=e.currentTarget;b.disabled=true;form.inert=true;
      try{
        if(await flush()){
          await api("plans/"+p.id,p.archived?"PATCH":"DELETE",p.archived?{version,archived:false}:{version});
          location.hash="plan";
        }
      }catch(err){notice(err.message);if(err.status===409){blocked=true;document.querySelector("#reread").hidden=false;}}
      finally{b.disabled=false;form.inert=false;}
    };
  }};
}
