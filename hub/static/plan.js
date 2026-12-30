import {english,formats,say,tr} from "./lang.js";
import {searchFor,esc,empty,chibi,source,section,card,pill,opt,table,api,notice,statuses,priorities} from "./ui.js";
import {formDraft,read as readDraft} from "./drafts.js";
import {alsoCalled,toRead} from "./shown.js";

const prefs={layout:"board",query:"",status:"",project:"",priority:"",archived:false};
const link=p=>'<a draggable="false" href="#plan/'+p.id+'">'+toRead(p.title,"host")+'</a>';
const selectOptions=(values,current)=>values.map(v=>opt(v,say(v),v===current)).join("");
function context(p){
  return '<p class="meta">'+[p.project,say(p.priority),p.target&&(tr`Target ${p.target}`),p.tags.join(" · ")].filter(Boolean).map(esc).join(" / ")+'</p>'+
    (p.checklist[1]?"<p>"+tr`Checklist ${p.checklist.join(" / ")}`+"</p>":'')+source(p.updated);
}
function matches(p,found){
  const text=[p.title,alsoCalled(p.title,"host"),p.project,...p.tags];
  return Boolean(p.archived)===prefs.archived && (!prefs.status||p.status===prefs.status) &&
    (!prefs.priority||p.priority===prefs.priority) && (!prefs.project||p.project===prefs.project) && found(text);
}
function planRows(data){
  const found=searchFor(prefs.query),items=data.plans.filter(p=>matches(p,found));
  if(!data.plans.length&&!prefs.archived)return empty(tr`Add your first plan`,"empty_plan");
  if(prefs.layout==="list"||prefs.archived){
    return table([tr`Plan`,tr`Status`,tr`Priority`,tr`Project`,tr`Target date`,tr`Checklist`,tr`Updated`],items.map(p=>[link(p),pill(p.status),esc(say(p.priority)),
      esc(p.project)||"—",esc(p.target)||"—",p.checklist[1]?p.checklist.join(" / "):"—",source(p.updated)]),tr`No matching plans`);
  }
  return '<div class="board">'+statuses.map(status=>{
    const cards=items.filter(p=>p.status===status).map(p=>card((link(p)+context(p))+'<form class="toolbar" data-move="'+p.id+'"><label>'+tr`Move to`+'<select name="status">'+selectOptions(statuses,p.status)+"</select></label><button>"+tr`Move`+"</button></form>").replace("<article",'<article draggable="true" data-plan="'+p.id+'"'));
    return '<div class="column" data-status="'+status+'"><h3>'+say(status)+'</h3><div class="stack">'+(cards.join("")||empty(tr`No plans`))+'</div></div>';
  }).join("")+'</div>';
}
// Puts a plan somewhere else and offers the way back. `version` is the one the change has to meet.
async function put(id,version,fields,words,back,toast){
  const {version:next}=await api("plans/"+id,"PATCH",{...fields,version});
  // Draws the list anew, or goes to it from the plan. Whoever has gone on since then stays where they are.
  const show=()=>{if(location.hash==="#plan")dispatchEvent(new HashChangeEvent("hashchange"));};
  if(location.hash==="#plan/"+id)location.hash="plan";else show();
  toast(words,()=>api("plans/"+id,"PATCH",{...back,version:next}).then(show).catch(err=>toast(err.message)));
}
export function planList(data,toast){
  const projects=[...new Set([...data.projects.map(p=>p.name),...data.plans.map(p=>p.project).filter(Boolean)])];
  const filter=(key,label,values)=>'<label>'+label+'<select data-filter="'+key+'">'+opt("",tr`All`)+selectOptions(values,prefs[key])+'</select></label>';
  const filters=()=>{
    const count=[prefs.status,prefs.priority,prefs.project].filter(Boolean).length;
    return tr`Filters`+(count?" · "+count:"");
  };
  const html='<div class="plan-head">'+chibi("whale","plan",tr`Write down what you want to do`)+'<form class="toolbar" id="new-plan"><label>'+tr`Plan title`+'<input name="title" required maxlength="300"></label><button class="primary">'+tr`Create plan`+'</button></form></div><div class="toolbar"><button data-mode="board" aria-pressed="'+(prefs.layout==="board")+'">'+tr`Board`+'</button><button data-mode="list" aria-pressed="'+(prefs.layout==="list")+'">'+tr`List`+'</button><button id="archive-filter" aria-pressed="'+prefs.archived+'">'+tr`Archive`+'</button></div><div class="toolbar"><label>'+tr`Search`+'<input id="plan-search" type="search" value="'+esc(prefs.query)+'" placeholder="'+tr`Title, project or tag`+'"></label>'+
    '<details id="plan-filters"><summary>'+filters()+'</summary><div class="toolbar">'+filter("status",tr`Status`,statuses)+filter("priority",tr`Priority`,priorities)+filter("project",tr`Project`,projects)+'</div></details></div><div id="plan-results">'+planRows(data)+"</div>";
  return {html,wire:()=>{
    const draw=()=>{
      const results=document.querySelector("#plan-results");
      results.innerHTML=planRows(data);
      const move=async(id,status)=>{
        const item=data.plans.find(p=>p.id===id);
        if(!item||status===item.status)return;
        results.inert=true;
        try{await put(id,item.version,{fields:{status}},tr`“${item.title}” moved to “${say(status)}”`,{fields:{status:item.status}},toast);}
        catch(err){notice(err.message);}
        finally{results.inert=false;}
      };
      // A card can be dragged into another column with the mouse. On a phone its own list does the same.
      let dragged=0;
      for(const box of results.querySelectorAll("[data-plan]")){
        box.ondragstart=e=>{dragged=Number(box.dataset.plan);e.dataTransfer.effectAllowed="move";e.dataTransfer.setData("text/plain","");};
        box.ondragend=()=>{dragged=0;};
      }
      for(const column of results.querySelectorAll("[data-status]")){
        column.ondragover=e=>{if(dragged){e.preventDefault();column.classList.add("over");}};
        column.ondragleave=e=>{if(!column.contains(e.relatedTarget))column.classList.remove("over");};
        column.ondrop=e=>{column.classList.remove("over");if(dragged){e.preventDefault();move(dragged,column.dataset.status);}};
      }
      for(const form of results.querySelectorAll("[data-move]"))form.onsubmit=e=>{e.preventDefault();move(Number(form.dataset.move),form.elements.status.value);};
    };
    document.querySelector("#plan-search").oninput=e=>{prefs.query=e.target.value;draw();};
    document.querySelectorAll("[data-filter]").forEach(s=>s.onchange=()=>{prefs[s.dataset.filter]=s.value;document.querySelector("#plan-filters summary").textContent=filters();draw();});
    document.querySelectorAll("[data-mode]").forEach(b=>b.onclick=()=>{
      prefs.layout=b.dataset.mode;
      document.querySelectorAll("[data-mode]").forEach(other=>other.setAttribute("aria-pressed",String(prefs.layout===other.dataset.mode)));draw();
    });
    document.querySelector("#archive-filter").onclick=e=>{prefs.archived=!prefs.archived;e.target.setAttribute("aria-pressed",String(prefs.archived));draw();};
    const kept=formDraft(document.querySelector("#new-plan"),"new-plan");
    document.querySelector("#new-plan").onsubmit=async e=>{
      e.preventDefault();const f=e.target,title=f.elements.title.value;
      const key=kept.creationKey();
      const b=f.querySelector("button");b.disabled=true;
      try{
        const p=await api("plans","POST",{key,fields:{title}});
        // A slow reply can arrive after another title was typed or the owner left the board.
        if(readDraft("new-plan")?.creationKey===key){
          kept.sent();
          // Back may have restored the same draft into a new form.
          const active=document.querySelector("#new-plan")?.elements.title;
          if(!f.isConnected&&active?.value===title)active.value="";
        }
        if(f.isConnected&&location.hash==="#plan"&&f.elements.title.value===title)location.hash="plan/"+p.id;
      }catch(err){if(f.isConnected)notice(err.message);}
      finally{b.disabled=false;}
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
export function planEditor(p,data,toast){
  const field=(key,type="text",attrs="")=>'<label>'+labels[key]+'<input name="'+key+'" type="'+type+'" value="'+esc(p[key])+'" '+attrs+'></label>';
  const select=(key,choices)=>'<label>'+labels[key]+'<select name="'+key+'">'+selectOptions(choices,p[key])+'</select></label>';
  const html='<div class="row"><a href="#plan">'+tr`← All plans`+"</a><span>"+source(p.updated)+'</span></div><form class="editor" id="editor">'+field("title","text",'required maxlength="300"')+'<div class="form-grid">'+select("status",statuses)+select("priority",priorities)+field("project","text",'maxlength="300" list="project-names"')+'<datalist id="project-names">'+data.projects.map(x=>opt(x.name)).join("")+"</datalist>"+field("target","date")+"<label>"+tr`Tags (separated by commas)`+'<input name="tags" value="'+esc(p.tags.join(", "))+'"></label></div><label>'+tr`Text`+' · Markdown<textarea name="body" maxlength="100000">'+esc(p.body)+'</textarea></label><div class="toolbar"><button class="primary" type="submit">'+tr`Save now`+'</button><small role="status" id="save-state"></small><button type="button" id="reread" hidden>'+tr`Discard my changes and reload`+"</button></div></form>"+section(tr`Preview`,'<div class="markdown card" id="preview">'+(p.html||empty(tr`No text yet`))+'</div><small id="check-progress">'+tr`Checklist ${p.checklist.join(" / ")}`+"</small>")+section(tr`History`,'<div id="history" class="stack">'+history(p.history)+'</div>')+'<button id="archive">'+(p.archived?tr`Restore plan`:tr`Move to archive`)+"</button>";
  let timer,flight,blocked=false,dirty=false,version=p.version,form,note,initial;
  const read=()=>{
    const values=Object.fromEntries(new FormData(form));
    // Single-line inputs and comma-separated tags cannot represent every value the CLI accepts.
    for(const key of ["title","project","body"])if(values[key]===initial[key])values[key]=p[key];
    values.tags=values.tags===initial.tags?p.tags:values.tags.split(/[,\uff0c]/).map(s=>s.trim()).filter(Boolean);
    return values;
  };
  async function saveLoop(){
    clearTimeout(timer);
    while(dirty && !blocked){
      if(!form.reportValidity()){
        note.textContent=tr`Entry incomplete. Nothing saved. Fill in the missing details.`;document.querySelector("#reread").hidden=false;return false;
      }
      const fields=read();
      dirty=false;note.textContent=tr`Saving…`;
      try{
        const result=await api("plans/"+p.id,"PATCH",{version,fields});
        version=result.version;
        const detail=await api("plans/"+p.id);
        if(detail.version!==version){const e=new Error(tr`Updated elsewhere. No overwrite. Reopen to check.`);e.status=409;throw e;}
        document.querySelector("#preview").innerHTML=detail.html||empty(tr`No text yet`);
        document.querySelector("#history").innerHTML=history(detail.history);
        document.querySelector("#check-progress").textContent=tr`Checklist ${detail.checklist.join(" / ")}`;
        document.querySelector("#reread").hidden=true;
        note.textContent=(tr`Saved`+" · "+formats.clock.format(detail.updated*1000));
      }catch(err){
        dirty=true;blocked=err.status===409;note.textContent=err.message;
        // While the server is away there is nothing to read again. The words stay here and are saved as soon as it is back.
        if(err.away){note.textContent+=(english?" ":"")+tr`Trying again by itself.`;timer=setTimeout(()=>{if(form.isConnected)flush();},4000);}
        else document.querySelector("#reread").hidden=false;
        return false;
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
    initial=Object.fromEntries(new FormData(form));
    form.oninput=()=>{dirty=true;if(blocked)return;note.textContent=tr`Waiting to save…`;clearTimeout(timer);timer=setTimeout(flush,650);};
    form.onsubmit=e=>{e.preventDefault();flush();};
    document.querySelector("#reread").onclick=()=>{dirty=false;blocked=false;location.reload();};
    document.querySelector("#archive").onclick=async e=>{
      const b=e.currentTarget;b.disabled=true;form.inert=true;
      try{
        if(await flush()){
          // The list shows where the plan is now.
          const away=!p.archived;
          prefs.archived=false;
          await put(p.id,version,{archived:away},away?tr`“${form.elements.title.value}” is in the archive`:tr`“${form.elements.title.value}” is back on the board`,{archived:!away},toast);
        }
      }catch(err){notice(err.message);if(err.status===409){blocked=true;document.querySelector("#reread").hidden=false;}}
      finally{b.disabled=false;form.inert=false;}
    };
  }};
}
