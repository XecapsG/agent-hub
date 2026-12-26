// Ask for a new workspace. The page only files the request: the host's controller sets it up.
import {say,tr} from "./lang.js";
import {answer,esc,opt,when} from "./ui.js";
import {dictation} from "./dictation.js";
import {gate,promptSwitch,tongue} from "./prompts.js";
import {targets} from "./targets.js";
import {forget,read,ready,write} from "./drafts.js";

const hub=targets.find(t=>t.id==="host").name;
const states={submitted:tr`Submitted`,opening:tr`Being set up`,open:tr`Ready`,failed:tr`Failed`};
const levels={low:tr`Low`,medium:tr`Medium`,high:tr`High`,xhigh:tr`Very high`,max:tr`Max`};
// A half-filled form survives closing the dialog and the page.
let draft=null;
const store=()=>{if(draft)write("new-project",draft);};
addEventListener("pagehide",store);
document.addEventListener("visibilitychange",store);

const project=(body,signal)=>answer(fetch("/controller/project",{signal,method:"POST",mode:"same-origin",redirect:"error",cache:"no-store",
  headers:{"X-Hub":"1","Content-Type":"application/json"},body:JSON.stringify(body)}),tr`No connection. Please try again.`);

export async function newProject({modal,sheet,panel,toast,guarded,filed}){
  modal(tr`New project`,"<small>"+tr`Reading the folders…`+"</small>");
  const loading=panel.firstChild;
  // Without an answer only the reason stays in the window, not the line that says it is still reading.
  const [info]=await Promise.all([project({op:"form"}),ready]).catch(error=>{
    if(panel.firstChild!==loading||!sheet.open)return [];
    panel.replaceChildren();throw error;
  });
  if(!sheet.open||panel.firstChild!==loading)return;
  const kept=draft||read("new-project")||{title:"",folder:"",fresh:false,name:"",purpose:"",model:info.model,effort:info.effort};
  modal(tr`New project`,`<form id="projectForm" class="stack">
    <p>${tr`Write down what you want to build. The ${esc(hub)} then sets up the workspace and a controller of its own, usually within a few minutes.`}</p>
    <label>${tr`Name (shown in the tab at the top)`}<input name="title" required maxlength="16" autocomplete="off" value="${esc(kept.title)}"></label>
    <label>${tr`Folder`}<select name="folder"><option value="">${tr`Create a new folder`}</option>
      ${info.folders.map(f=>opt(f,f,f===kept.folder)).join("")}</select></label>
    <label class="fresh">${tr`Name of the new folder`}<input name="name" maxlength="24" pattern="[A-Za-z][A-Za-z0-9_\\-]*" autocomplete="off" spellcheck="false"
      placeholder="${tr`for example star-game`}" aria-describedby="folderRule" value="${esc(kept.name)}"><small id="folderRule">${tr`Starts with a letter. Only letters, digits, - and _`}</small></label>
    <small class="old" hidden>${tr`Existing files are left alone. Only a folder named ${document.documentElement.dataset.hub.split(":")[0]} with the task board is added.`}</small>
    <label>${tr`What is this project for`}<textarea name="purpose" required rows="5" maxlength="4000" placeholder="${tr`Just use your own words`}">${esc(kept.purpose)}</textarea></label>
    <div class="row"><button type="button" class="soft project-mic" aria-pressed="false"><span>${tr`Voice input`}</span></button><span class="project-tongue"></span><button type="button" class="soft project-swap" hidden></button><small class="project-hint fill" role="status"></small></div>
    <small class="project-reader" hidden>${tr`Only Claude puts these words into English. No other AI gets them for that.`}</small>
    <div class="row project-engine"><label>${tr`Model`}<select name="model">${Object.entries(info.models).map(([id,name])=>opt(id,name,id===kept.model)).join("")}</select></label>
      <label>${tr`Reasoning effort`}<select name="effort">${info.efforts.map(e=>opt(e,levels[e]||e,e===kept.effort)).join("")}</select></label></div>
    <button class="primary">${tr`Submit`}</button></form>
    <div id="projectList"></div>`);
  const form=panel.querySelector("#projectForm"),fields=form.elements,mic=form.querySelector(".project-mic");
  const list=panel.querySelector("#projectList"),hint=text=>{form.querySelector(".project-hint").textContent=text;};
  let pending;
  // Nobody knows yet whether the project will be private. No workspace can have this name, so only Claude reads the words, see alone() in controller/english.py.
  const way=gate("new project"),switches=promptSwitch();
  form.querySelector(".project-reader").hidden=!switches.length;
  form.querySelector(".project-tongue").replaceWith(...switches);
  const own=tongue({text:fields.purpose,swap:form.querySelector(".project-swap"),kept:kept.tongue,changed:()=>keep(),hint,...way});
  const voice=dictation({text:fields.purpose,mic,hint,controls:keep,...way,turned:own.turned,wanted:own.wanted});
  // What is missing is said in the language of the page. A browser says it in its own.
  form.addEventListener("invalid",({target})=>{
    target.setCustomValidity("");
    if(!target.validity.valid)target.setCustomValidity(target.validity.valueMissing?tr`Please fill this in.`:tr`Starts with a letter. Only letters, digits, - and _`);
  },true);
  function keep(save=true){
    if(!sheet.open||!form.isConnected||!fields.title)return;
    for(const field of fields)field.setCustomValidity?.("");
    draft={title:fields.title.value,folder:fields.folder.value,name:fields.name.value,purpose:fields.purpose.value,
      model:fields.model.value,effort:fields.effort.value,tongue:own.kept};
    const fresh=!fields.folder.value;
    form.querySelector(".fresh").hidden=!fresh;
    form.querySelector(".old").hidden=fresh;
    fields.name.required=fresh;
    fields.name.disabled=!fresh;
    if(save)store();  // Reload checks for a full browser before pagehide.
  }
  function show(items){
    list.innerHTML=items.length?"<h2>"+tr`Submitted projects`+"</h2>"+items.map(p=>`<div class="project-row" data-state="${p.state}">
      <b class="fade fill">${esc(p.title)}</b><span class="project-state">${states[p.state]}</span>
      ${p.state==="open"?`<button type="button" class="soft" data-open="${esc(p.id)}">${tr`Open`}</button>`:""}
      <small>${p.note?esc(say(p.note)):when(p.at)}</small></div>`).join(""):"";
    for(const b of list.querySelectorAll("[data-open]"))b.onclick=()=>{
      sheet.close();
      location.hash="#chat/"+b.dataset.open;
    };
  }
  function stop(){
    clearInterval(timer);
    pending?.abort();
    voice.stop(true);
  }
  async function poll(){
    if(!form.isConnected||!sheet.open)return stop();
    if(document.hidden||pending)return;
    pending=new AbortController();
    const limit=setTimeout(()=>pending.abort(),30000);
    try{
      const result=await project({op:"progress"},pending.signal);
      if(!pending.signal.aborted)show(result.items);
    }catch{/* Keep the last states. */}
    finally{clearTimeout(limit);pending=null;}
  }
  const timer=setInterval(poll,4000);
  sheet.addEventListener("close",stop,{once:true});
  form.oninput=keep;
  mic.onclick=()=>{
    if(voice.current()){voice.stop();return;}
    if(document.querySelector('.composer #mic[aria-pressed="true"]')){hint(tr`A chat is recording. Please finish that first.`);return;}
    voice.start();
  };
  form.onsubmit=guarded(async event=>{
    event.preventDefault();
    if(voice.current()&&!await voice.stop())return;
    if(!sheet.open||!form.isConnected)return;
    try{await own.ready();}catch(err){if(!sheet.open||!form.isConnected){own.kept.failed="";return;}throw err;}
    if(!sheet.open||!form.isConnected)return;
    keep();
    const fresh=!draft.folder,sent=JSON.stringify(draft);
    const result=await project({op:"submit",title:draft.title.trim(),folder:fresh?draft.name.trim():draft.folder,fresh,
      purpose:own.words().trim(),said:own.said(),model:draft.model,effort:draft.effort});
    // Escape may have let the owner start the next project while this one was in flight.
    if(JSON.stringify(draft)===sent){
      draft=null;
      forget("new-project");
    }
    pending?.abort();  // It was asked before this project was filed.
    form.replaceChildren();
    form.insertAdjacentHTML("beforeend",`<p><b>${tr`Submitted. `}</b>${result.online?tr`${esc(hub)} has received it. Once it is set up, this changes to “Ready”.`:tr`${esc(hub)} is offline right now. It will see this once it is back.`}</p>`);
    show(result.items);
    toast(tr`New project submitted`);
    filed();
  });
  keep(false);
  show(info.items);
  way.renew();
  // On a phone the keyboard would cover half of the form.
  if(!matchMedia("(hover:none)").matches)fields.title.focus();
}
