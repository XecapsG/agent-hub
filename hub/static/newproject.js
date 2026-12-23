// Ask for a new workspace. The page only files the request: the host's controller sets it up.
import {say,tr} from "./lang.js";
import {esc,opt,when} from "./ui.js";
import {dictation} from "./dictation.js";
import {targets} from "./targets.js";

const hub=targets.find(t=>t.id==="host").name;
const states={submitted:tr`Submitted`,opening:tr`Being set up`,open:tr`Ready`,failed:tr`Failed`};
const levels={low:tr`Low`,medium:tr`Medium`,high:tr`High`,xhigh:tr`Very high`,max:tr`Max`};
// A half-filled form survives closing the dialog, not a reload.
let draft=null;
// It also survives a reload, for example when the language changes.
const KEPT=document.documentElement.dataset.hub+"-new-project";
try{draft=JSON.parse(sessionStorage.getItem(KEPT));sessionStorage.removeItem(KEPT);}catch{/* Nothing was kept. */}
addEventListener("pagehide",()=>{try{if(draft)sessionStorage.setItem(KEPT,JSON.stringify(draft));}catch{/* Private window. */}});

function ask(action,body,signal){
  return fetch("/controller/"+action,{method:"POST",mode:"same-origin",redirect:"error",cache:"no-store",signal,
    headers:{"X-Hub":"1","Content-Type":"application/json"},body:JSON.stringify(body)});
}
async function project(body){
  const res=await ask("project",body),data=await res.json();
  if(!res.ok)throw new Error(say(data.error)||tr`No connection. Please try again.`);
  return data;
}

export async function newProject({modal,sheet,panel,toast,guarded}){
  modal(tr`New project`,"<small>"+tr`Reading the folders…`+"</small>");
  const info=await project({op:"form"});
  if(!sheet.open)return;
  const kept=draft||{title:"",folder:"",fresh:false,name:"",purpose:"",model:info.model,effort:info.effort};
  modal(tr`New project`,`<form id="projectForm" class="stack">
    <p>${tr`Write down what you want to build. The ${esc(hub)} then sets up the workspace and a controller of its own, usually within a few minutes.`}</p>
    <label>${tr`Name (shown in the tab at the top)`}<input name="title" required maxlength="16" autocomplete="off" value="${esc(kept.title)}"></label>
    <label>${tr`Folder`}<select name="folder"><option value="">${tr`Create a new folder`}</option>
      ${info.folders.map(f=>opt(f,f,f===kept.folder)).join("")}</select></label>
    <label class="fresh">${tr`Name of the new folder`}<input name="name" maxlength="24" pattern="[A-Za-z][A-Za-z0-9_\\-]*" autocomplete="off" spellcheck="false"
      placeholder="${tr`for example star-game`}" title="${tr`Starts with a letter. Only letters, digits, - and _`}" value="${esc(kept.name)}"></label>
    <small class="old" hidden>${tr`Existing files are left alone. Only a folder named ${document.documentElement.dataset.hub} with the task board is added.`}</small>
    <label>${tr`What is this project for`}<textarea name="purpose" required rows="5" maxlength="4000" placeholder="${tr`Just use your own words`}">${esc(kept.purpose)}</textarea></label>
    <div class="row"><button type="button" class="soft project-mic" aria-pressed="false"><span>${tr`Voice input`}</span></button><small class="project-hint fill" role="status"></small></div>
    <div class="row project-engine"><label>${tr`Model`}<select name="model">${Object.entries(info.models).map(([id,name])=>opt(id,name,id===kept.model)).join("")}</select></label>
      <label>${tr`Reasoning effort`}<select name="effort">${info.efforts.map(e=>opt(e,levels[e]||e,e===kept.effort)).join("")}</select></label></div>
    <button class="primary">${tr`Submit`}</button></form>
    <div id="projectList"></div>`);
  const form=panel.querySelector("#projectForm"),fields=form.elements,mic=form.querySelector(".project-mic");
  const list=panel.querySelector("#projectList"),hint=text=>{form.querySelector(".project-hint").textContent=text;};
  let ticket="",timer;
  const voice=dictation({text:fields.purpose,mic,hint,controls:keep,post:(action,data,signal)=>ask(action,data,signal),ticket:()=>ticket,renew:admit});
  // Speech needs the same short-lived pass as the chat of the host's controller.
  async function admit(){
    try{
      const res=await ask("status",{renew:true},AbortSignal.timeout(15000));
      ticket=res.ok?(await res.json()).ticket:"";
    }catch{ticket="";}
  }
  function keep(){
    draft={title:fields.title.value,folder:fields.folder.value,name:fields.name.value,purpose:fields.purpose.value,
      model:fields.model.value,effort:fields.effort.value};
    const fresh=!fields.folder.value;
    form.querySelector(".fresh").hidden=!fresh;
    form.querySelector(".old").hidden=fresh;
    fields.name.required=fresh;
    fields.name.disabled=!fresh;
  }
  function show(items){
    list.innerHTML=items.length?"<h2>"+tr`Submitted projects`+"</h2>"+items.map(p=>`<div class="project-row" data-state="${p.state}">
      <b class="fade fill">${esc(p.title)}</b><span class="project-state">${states[p.state]}</span>
      ${p.state==="open"?`<button type="button" class="soft" data-open="${esc(p.id)}">${tr`Open`}</button>`:""}
      <small>${p.note?esc(say(p.note)):when(p.at)}</small></div>`).join(""):"";
    for(const b of list.querySelectorAll("[data-open]"))b.onclick=()=>{
      sheet.close();
      if(document.querySelector('nav [data-go="chat/'+b.dataset.open+'"]'))location.hash="#chat/"+b.dataset.open;
      // This page was loaded before the workspace existed.
      else{history.replaceState(null,"","#chat/"+b.dataset.open);document.querySelector("#refresh").click();}
    };
  }
  async function poll(){
    if(!form.isConnected||!sheet.open){clearInterval(timer);voice.stop(true);return;}
    if(document.hidden)return;
    try{show((await project({op:"progress"})).items);}catch{/* Keep the last states. */}
  }
  timer=setInterval(poll,4000);
  sheet.addEventListener("close",()=>voice.stop(true),{once:true});
  form.oninput=keep;
  mic.onclick=()=>{
    if(voice.current()){voice.stop();return;}
    if(document.querySelector('.composer #mic[aria-pressed="true"]')){hint(tr`A chat is recording. Please finish that first.`);return;}
    voice.start();
  };
  form.onsubmit=guarded(async event=>{
    event.preventDefault();
    if(voice.current())await voice.stop();
    keep();
    const fresh=!draft.folder;
    const result=await project({op:"submit",title:draft.title.trim(),folder:fresh?draft.name.trim():draft.folder,fresh,
      purpose:draft.purpose.trim(),model:draft.model,effort:draft.effort});
    draft=null;
    form.replaceChildren();
    form.insertAdjacentHTML("beforeend",`<p><b>${tr`Submitted. `}</b>${result.online?tr`${esc(hub)} has received it. Once it is set up, this changes to “Ready”.`:tr`${esc(hub)} is offline right now. It will see this once it is back.`}</p>`);
    show(result.items);
    toast(tr`New project submitted`);
  });
  keep();
  show(info.items);
  admit();
}
