// Ask for a new workspace. The page only files the request: the host's controller sets it up.
import {say,tr} from "./lang.js";
import {answer,esc,opt,when} from "./ui.js";
import {dictation} from "./dictation.js";
import {gate,promptSwitch,tongue} from "./prompts.js";
import {targets} from "./targets.js";
import {forget,read,ready,write} from "./drafts.js";

const hub=targets.find(t=>t.id==="host").name;
const states={submitted:tr`Submitted`,opening:tr`Being set up`,open:tr`Ready`,failed:tr`Failed`};
const levels={low:"Low",medium:"Medium",high:"High",xhigh:"Very high",max:"Max"};
// A half-filled form survives closing the dialog and the page.
let draft=null;
const store=()=>{if(draft)write("new-project",draft);};
addEventListener("pagehide",store);
document.addEventListener("visibilitychange",store);

const waits={
  review:tr`Waiting for review. Check the host chat for updates.`,offline:tr`The host is offline. Your request is queued.`,
  paused:tr`Controller switching or access limited. Nothing opened. Reopen later.`,claude:tr`Review will start when Claude is the host controller.`,
  stopped:tr`The review message was stopped. Check the host chat.`,setup:tr`Preparing the folder and task board.`,
  answer:tr`Waiting up to five minutes for the first reply.`,slow:tr`Over five minutes have passed. Check the host chat.`,
  manual:tr`Workspace created. Open the offline chat for start instructions.`
};

// Use a plain folder name even for a title in another script. Never import a folder by guessing.
function suggest(title,info){
  const base=title.trim().toLowerCase().replace(/[^a-z0-9]+/g,"-").replace(/^-|-$/g,"");
  if(base)return /^[a-z]/.test(base)&&!/^(con|prn|aux|nul|com[1-9]|lpt[1-9])$/.test(base)?base:"project-"+base;
  const taken=new Set([...info.folders,...info.items.map(p=>p.id)].map(s=>s?.toLowerCase()));
  let name="project";
  for(let n=2;taken.has(name);n++)name="project-"+n;
  return name;
}

async function project(body,control=new AbortController()){
  const limit=setTimeout(()=>control.abort(),30000);
  try{
    return await answer(fetch("/controller/project",{signal:control.signal,method:"POST",mode:"same-origin",redirect:"error",cache:"no-store",
      headers:{"X-Hub":"1","Content-Type":"application/json"},body:JSON.stringify(body)}),tr`Connection failed. Result unknown. Check the chat.`);
  }catch(err){
    if(body.op==="submit"&&!err.status)throw new Error(tr`Submission unconfirmed. Your draft is saved. Check Submitted projects below first.`);
    if(control.signal.aborted)throw new Error(tr`Connection failed. Result unknown. Check the chat.`);
    throw err;
  }finally{clearTimeout(limit);}
}

export async function newProject({modal,sheet,panel,toast,guarded,filed}){
  modal(tr`New project`,"<small>"+tr`Reading the folders…`+"</small>");
  const loading=panel.firstChild;
  // Without an answer only the reason stays in the window, not the line that says it is still reading.
  const [info]=await Promise.all([project({op:"form"}),ready]).catch(error=>{
    if(panel.firstChild!==loading||!sheet.open)return [];
    panel.replaceChildren();throw error;
  });
  if(!sheet.open||panel.firstChild!==loading)return;
  const review=info.review,byCodex=review?.holder==="codex",available=review?.available!==false;
  const selectable=info.controllers?.includes("codex");
  const kept=draft||read("new-project")||{title:"",folder:"",fresh:false,name:"",purpose:"",model:info.model,effort:info.effort};
  const missing=kept.folder&&!info.folders.includes(kept.folder);
  modal(tr`New project`,`<form id="projectForm" class="stack">
    ${review?"":`<p>${tr`After submission, ${esc(hub)} usually creates the workspace and controller in minutes.`}</p>`}
    ${review?`<div class="project-review"><b>${tr`Project setup review`} · ${byCodex?"Codex":"Claude"}</b>
      <small>${!available?tr`Controller switching or access limited. Nothing opened. Reopen later.`:byCodex?tr`Codex reviews only the name, ID and setup options. The project description stays with Claude.`:tr`Claude reviews setup and receives the project description.`}</small></div>`:""}
    <label>${tr`Project name`}<input name="title" required maxlength="16" autocomplete="off" value="${esc(kept.title)}"></label>
    <label>${tr`First sentence`}<textarea name="purpose" required rows="5" maxlength="4000" placeholder="${tr`What do you want to do?`}">${esc(kept.purpose)}</textarea></label>
    <div class="row"><button type="button" class="soft project-mic" aria-pressed="false"><span>${tr`Voice input`}</span></button><span class="project-tongue"></span><button type="button" class="soft project-swap" hidden></button><small class="project-hint fill" role="status"></small></div>
    <small class="project-reader" hidden>${tr`Only Claude puts these words into English. No other AI gets them for that.`}</small>
    ${selectable?`<label>${tr`New project controller`}<select name="controller"><option value="claude">Claude</option><option value="codex" ${kept.controller==="codex"?"selected":""}>Codex</option></select></label>`:""}
    <details${kept.folder?" open":""}><summary>${tr`More`} · <span class="project-folder"></span></summary>
      <label>${tr`Folder`}<select name="folder"><option value="">${tr`Create a new folder`}</option>
        ${missing?opt(kept.folder,kept.folder,true):""}${info.folders.map(f=>opt(f,f,f===kept.folder)).join("")}</select></label>
      <label class="fresh">${tr`Name of the new folder`}<input name="name" maxlength="24" pattern="[A-Za-z][A-Za-z0-9_\\-]*" autocomplete="off" spellcheck="false"
        placeholder="${tr`for example star-game`}" aria-describedby="folderRule" value="${esc(kept.name)}"><small id="folderRule">${tr`Starts with a letter. Only letters, digits, - and _`}</small></label>
      <small class="old" hidden>${tr`Existing files are left alone. Only a folder named ${document.documentElement.dataset.hub.split(":")[0]} with the task board is added.`}</small>
      <div class="row project-engine">
        <label class="project-model">${!selectable&&byCodex?tr`New project controller`+" · Claude":tr`Model`}<select name="model">${Object.entries(info.models).map(([id,name])=>opt(id,name,id===kept.model)).join("")}</select></label>
        <label>${tr`Reasoning effort`}<select name="effort">${info.efforts.map(e=>opt(e,levels[e]||e,e===kept.effort)).join("")}</select></label></div>
    </details>
    <button class="primary"${available?"":" disabled"}>${byCodex?tr`Submit for Codex review`:tr`Submit`}</button></form>
    <small class="project-status" role="status"></small><div id="projectList"></div>`);
  const form=panel.querySelector("#projectForm"),fields=form.elements,mic=form.querySelector(".project-mic");
  const list=panel.querySelector("#projectList"),hint=text=>{form.querySelector(".project-hint").textContent=text;};
  const more=form.querySelector("details"),submit=form.querySelector(".primary"),status=panel.querySelector(".project-status");
  let pending;
  const provider=selectable?fields.controller:null;
  const initialReview=form.querySelector(".project-review small")?.textContent;
  const efforts={claude:kept.claudeEffort||kept.effort,codex:kept.codexEffort||"medium"};
  let prior="";
  function pickController(){
    const folder=fields.folder.value,unavailable=folder&&!info.folders.includes(folder);
    const isPrivate=info.claudeOnly?.includes(folder)||false;
    submit.disabled=!available||!!unavailable||byCodex&&isPrivate;
    if(!provider)return;
    provider.options[1].disabled=isPrivate;
    if(isPrivate)provider.value="claude";
    const choice=provider.value,using=choice==="codex";
    if(prior!==choice){
      if(prior)efforts[prior]=fields.effort.value;
      const allowed=using?info.codexEfforts:info.efforts;
      const selected=allowed.includes(efforts[choice])?efforts[choice]:using?"medium":info.effort;
      fields.effort.innerHTML=allowed.map(e=>opt(e,levels[e]||e,e===selected)).join("");
      form.querySelector(".project-model").hidden=using;
      prior=choice;
    }
    const label=form.querySelector(".project-review small");
    if(label&&available)label.textContent=unavailable?tr`The folder in your draft is unavailable. Choose another under More.`:
      isPrivate&&byCodex?tr`This project is for Claude only. Submit when Claude is the host controller.`:
      isPrivate?tr`This project permits only Claude as its controller.`:
      !using?initialReview:tr`Only Codex as project controller gets the description. By default it can edit files directly, run programs and deploy. Check project access first.`;
  }

  // A project with no known privacy policy cannot use the external translator.
  const way=gate("new project"),switches=info.originalOnly?[]:promptSwitch();
  form.querySelector(".project-reader").hidden=!switches.length;
  form.querySelector(".project-tongue").replaceWith(...switches);
  const own=info.originalOnly?{ready:()=>{},wanted:()=>false,words:()=>fields.purpose.value,said:()=>undefined}:
    tongue({text:fields.purpose,swap:form.querySelector(".project-swap"),kept:kept.tongue,changed:()=>keep(),hint,...way});
  const voice=dictation({text:fields.purpose,mic,hint,controls:keep,...way,turned:own.turned,wanted:own.wanted});
  // What is missing is said in the language of the page. A browser says it in its own.
  form.addEventListener("invalid",({target})=>{
    if(target===fields.name)more.open=true;
    target.setCustomValidity("");
    if(!target.validity.valid)target.setCustomValidity(target.validity.valueMissing?tr`Required field empty. Nothing submitted. Fill in this field.`:tr`Starts with a letter. Only letters, digits, - and _`);
  },true);
  function keep(save=true){
    if(!sheet.open||!form.isConnected||!fields.title)return;
    for(const field of fields)field.setCustomValidity?.("");
    pickController();
    if(provider)efforts[provider.value]=fields.effort.value;
    draft={...(provider?{controller:provider.value,claudeEffort:efforts.claude,codexEffort:efforts.codex}:{}),title:fields.title.value,folder:fields.folder.value,name:fields.name.value,purpose:fields.purpose.value,
      model:fields.model.value,effort:fields.effort.value,tongue:own.kept};
    const fresh=!fields.folder.value;
    form.querySelector(".fresh").hidden=!fresh;
    form.querySelector(".old").hidden=fresh;
    fields.name.placeholder=draft.title.trim()?suggest(draft.title,info):tr`for example star-game`;
    form.querySelector(".project-folder").textContent=draft.folder||draft.name||(draft.title.trim()?fields.name.placeholder:tr`Create a new folder`);
    fields.name.disabled=!fresh;
    if(save)store();  // Reload checks for a full browser before pagehide.
  }
  function show(items){
    status.textContent="";
    list.innerHTML=items.length?"<h2>"+tr`Submitted projects`+"</h2>"+items.map(p=>`<div class="project-row" data-state="${p.state}">
      <b class="fade fill">${esc(p.title)}</b><span class="project-state">${p.waiting==="manual"?tr`Chat offline`:states[p.state]}</span>
      ${p.state==="open"?`<button type="button" class="soft" data-open="${esc(p.id)}">${tr`Open`}</button>`:""}
      <small>${p.note?esc(say(p.note)):waits[p.waiting]||when(p.at)}</small></div>`).join(""):"";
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
    const request=pending=new AbortController();
    try{
      const result=await project({op:"progress"},request);
      if(pending===request&&!request.signal.aborted)show(result.items);
    }catch{
      if(sheet.open&&form.isConnected&&pending===request)
        status.textContent=tr`Progress update failed. Showing the last result until the next refresh.`;
    }finally{if(pending===request)pending=null;}
  }
  const timer=setInterval(poll,4000);
  sheet.addEventListener("close",stop,{once:true});
  form.oninput=keep;
  mic.onclick=()=>{
    if(voice.current()){voice.stop();return;}
    if(document.querySelector('.composer #mic[aria-pressed="true"]')){hint(tr`Chat recording in progress. New recording not started. Finish that recording first.`);return;}
    voice.start();
  };
  form.onsubmit=guarded(async event=>{
    event.preventDefault();
    if(submit.disabled||voice.current()&&!await voice.stop())return;
    if(!sheet.open||!form.isConnected)return;
    try{await own.ready();}catch(err){if(!sheet.open||!form.isConnected){own.kept.failed="";return;}throw err;}
    if(!sheet.open||!form.isConnected)return;
    keep();
    const fresh=!draft.folder,sent=JSON.stringify(draft);
    const result=await project({op:"submit",...(review?{reviewShift:review.number}:{}),title:draft.title.trim(),folder:fresh?draft.name.trim()||suggest(draft.title,info):draft.folder,fresh,
      purpose:own.words().trim(),said:own.said(),...(provider?{controller:draft.controller}:{}),
      model:draft.controller==="codex"?"codex":draft.model,effort:draft.effort}).catch(error=>{
        if(form.isConnected&&sheet.open&&error.status)more.open=true;
        throw error;
      });
    // Escape may have let the owner start the next project while this one was in flight.
    if(JSON.stringify(draft)===sent){
      draft=null;
      forget("new-project");
    }
    pending?.abort();  // It was asked before this project was filed.
    pending=null;
    form.replaceChildren();
    form.insertAdjacentHTML("beforeend",`<p><b>${tr`Submitted. `}</b>${tr`Check progress below.`}</p>`);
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
