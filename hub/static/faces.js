// One face per agent, drawn by chance from the pictures the owner left on. Every controller has a face of its own.
// Which faces exist comes from index.json, so a new drawing needs no change here.
import {tr} from "./lang.js";
import {esc,fold} from "./ui.js";
import {answered,index,look,onLook,save} from "./look.js";
import {backgroundPanel} from "./backgrounds.js";
import {targets as table} from "./targets.js";

const titles={claude:"Claude",codex:"Codex",gemini:"Gemini",grok:"Grok",deepseek:"DeepSeek"};
export const agentPath="M4.6 5.3c0-.9 1-1.3 1.6-.8L9.1 7a9.8 9.8 0 0 1 5.8 0l2.9-2.5c.6-.5 1.6-.1 1.6.8v7.3c0 4-3.3 7-7.4 7s-7.4-3-7.4-7zM9.3 12.1v1.1M14.7 12.1v1.1M10.6 15.6q.7.8 1.4 0 .7.8 1.4 0";
const nobody='<svg class="i duo" aria-hidden="true" viewBox="0 0 24 24"><path d="'+agentPath+'"/></svg>';
// Each caller writes one rule per line. Older Safari can edit a same-origin sheet.
// Give each writer its own group so a redraw cannot remove the other one's rules.
export function styleSheet(){
  if(document.adoptedStyleSheets){
    const own=new CSSStyleSheet();
    document.adoptedStyleSheets=[...document.adoptedStyleSheets,own];
    return own;
  }
  const base=document.styleSheets[document.styleSheets.length-1];
  const group=base.cssRules[base.insertRule("@media all {}",base.cssRules.length)];
  return {replaceSync(text){
    while(group.cssRules.length)group.deleteRule(group.cssRules.length-1);
    for(const rule of text.split("\n"))if(rule)group.insertRule(rule,group.cssRules.length);
  }};
}
const sheet=styleSheet();
let written="",near=[],rest=[],home="host",section=null,open="backgrounds";
const guests={};  // Temporary consultations live in this page only.
const plains={};  // What an agent with a conversation shows until the owner gives it a face.
const controllers=table.filter(t=>t.kind==="controller").map(t=>t.id);
document.addEventListener("joined",({detail:t})=>{if(t.kind==="controller")controllers.push(t.id);update();});

export const avatar=name=>/codex|gpt-|astra/i.test(name)?"Codex":/claude|opus/i.test(name)?"Claude":/gemini|carbon|neon/i.test(name)?"Gemini":/grok/i.test(name)?"Grok":/deepseek|whale/i.test(name)?"Deepseek":"";
// Claude's drawings look alike when small. This is their order from the most different on: dark and straight ahead, pale with a
// wink, laughing in red light, laughing with the flower on the other side. Faces nobody chose are given out in this order.
const APART={claude:[0,2,4,3,6,1,5]};
const numbers=model=>Object.keys(index.faces[model]||{}).map(Number);
const file=(model,n)=>`/img/face_${model}_${n}.webp?v=${index.faces[model][n]}`;
// Switched off means this drawing. Another drawing under the same number starts switched on.
const isOff=(model,n)=>look.off[model+"_"+n]===index.faces[model][n];
// Number 0 is the controller's until the owner picks another. A model without it never runs a controller.
function lead(model){
  const all=numbers(model),pick=look.lead[model];
  return all.includes(0)?all.includes(pick)?pick:0:undefined;
}
// The face the owner chose for a controller or for an agent with a conversation, if any.
function chosen(id,model){
  const pick=id==="host"?look.lead[model]:look.leads[id+"/"+model];
  return numbers(model).includes(pick)?pick:undefined;
}
// The faces of all controllers: the owner's choice, or else what a controller got before, also when the owner gives the same face to
// another one, because a choice changes nobody else. A new controller gets a face that is still free.
const autoKey=(id,model)=>`${APART[model]?"apart":"lead"}/${id}/${model}`;
function leaders(model){
  const faces={host:lead(model)},waiting=[];
  if(faces.host===undefined)return {};
  const others=controllers.filter(id=>id!=="host"),list=numbers(model).filter(n=>n===faces.host||!isOff(model,n));
  const held=n=>Object.values(faces).filter(v=>v===n).length;
  for(const id of others){const n=chosen(id,model);if(n!==undefined)faces[id]=n;}
  for(const id of others)if(!(id in faces)){
    const own=look.seats[autoKey(id,model)];
    if(list.includes(own))faces[id]=own;
    else waiting.push(id);
  }
  for(const id of waiting){
    const least=Math.min(...list.map(held)),free=list.filter(n=>held(n)===least);
    // Number 0 is drawn for a controller, so it goes first when the host wears another.
    faces[id]=free.includes(0)?0:next(model,autoKey(id,model),free);
  }
  return faces;
}
// What agents may get. One face always stays: the controller's, or else the first.
function pool(model){
  const all=numbers(model),owner=lead(model),on=all.filter(n=>n!==owner&&!isOff(model,n));
  return on.length?on:[owner??all[0]];
}
function chance(text){
  let h=2166136261;
  for(const c of text)h=Math.imul(h^c.codePointAt(0),16777619);
  h=Math.imul(h^h>>>16,2246822507);
  h=Math.imul(h^h>>>13,3266489909);
  return (h^h>>>16)>>>0;
}
// The favourite of the remaining faces stays the favourite when any other face goes.
const favourite=(key,list)=>list.reduce((a,b)=>chance(key+"/"+b)>chance(key+"/"+a)?b:a);
const next=(model,key,list)=>APART[model]?.find(n=>list.includes(n))??favourite(key,list);
// An agent such as codex:ohm is one agent everywhere. Work without a named agent goes by its own id.
const keyOf=(name,id)=>String(name).includes(":")?String(name):id.split("/").slice(0,3).join("/");
const given=key=>guests[key]??look.seats[key];
function numberOf(model,key){
  const list=pool(model),own=given(key);
  if(!key)return lead(model)??list[0];
  const chat=key.startsWith("chat/")&&table.find(t=>t.id===key.slice(5));
  if(chat){
    const faces=leaders(model),pick=faces[chat.id]??chosen(chat.id,model),free=list.filter(n=>n!==faces[chat.parent]);
    return pick??next(model,key,free.length?free:list);
  }
  return list.includes(own)?own:favourite(key,list);
}
function shape(who,key){
  const model=who.toLowerCase();
  if(plains[key]&&chosen(key.slice(5),model)===undefined)return ["portrait "+who,plains[key]];
  return numbers(model).length?[`portrait ${who} f${numberOf(model,key)}`,""]:["portrait "+who,nobody];
}
// The AI whose face the owner chose for a chat, for the character of the small window.
export function picked(id,name){
  const model=avatar(name).toLowerCase();
  return chosen(id,model)===undefined?"":model;
}
// A chat goes by chat/<id>, for controllers too. Without an id it is any session of that model.
export function face(name,id="",plain=""){
  const who=avatar(name),key=keyOf(name,id);
  if(plain)plains[key]=plain;
  const [style,inner]=shape(who,key);
  return `<span class="${style}"${who?` data-face="${esc(key)}"`:""}>${inner}</span>`;
}

// Rows are [name, id]. Agents listed together get different faces while one is free, and keep them from then on.
// Folded rows only fill what is missing, so opening a group never moves a face.
// They leave the face of the controller above them alone as well.
export function seat(listed=near,folded=rest,space=home){
  near=listed;rest=folded;home=space;
  if(!answered())return;
  const used={},seats={},done=new Set(),pools={};
  const give=(model,key,n)=>{
    used[model+"_"+n]=(used[model+"_"+n]||0)+1;
    done.add(key);
    if(n===given(key))return;
    if(key.startsWith("consult/"))guests[key]=n;
    else seats[key]=n;
  };
  for(const model of Object.keys(titles)){
    const faces=leaders(model);
    // Folded tasks can number in the thousands. They share the same choices during one draw.
    if(numbers(model).length)pools[model]=pool(model);
    for(const id of controllers)if(id!=="host"&&id in faces&&chosen(id,model)===undefined&&look.seats[autoKey(id,model)]!==faces[id])seats[autoKey(id,model)]=faces[id];
    if(home!=="host"&&home in faces)used[model+"_"+faces[home]]=1;
  }
  for(const rows of [near,rest]){
    const agents=[...new Map(rows.map(([name,id])=>[keyOf(name,id),avatar(name).toLowerCase()]))]
      .filter(([key,model])=>key&&!done.has(key)&&pools[model]).sort((a,b)=>a[0]<b[0]?-1:1);
    const count=(model,n)=>used[model+"_"+n]||0,waiting=[];
    for(const [key,model] of agents){
      const own=given(key),holds=pools[model].includes(own);
      if(holds&&(rows===rest||!count(model,own)))give(model,key,own);
      else waiting.push([key,model,holds]);
    }
    // Those who share a face come before newcomers.
    for(const [key,model,holds] of waiting.sort((a,b)=>b[2]-a[2])){
      const list=pools[model],least=Math.min(...list.map(n=>count(model,n)));
      give(model,key,holds&&least?given(key):next(model,key,list.filter(n=>count(model,n)===least)));
    }
  }
  if(Object.keys(seats).length)save({seats});
}
// Brings every face on the page up to date.
function dress(){
  let text="";
  for(const model of Object.keys(titles)){
    for(const n of numbers(model))text+=`.portrait.${model[0].toUpperCase()+model.slice(1)}.f${n}{background-image:url("${file(model,n)}")}\n`;
    if(numbers(model).length)document.documentElement.style.setProperty("--face-"+model,`url("${file(model,numberOf(model,""))}")`);
  }
  // In a chat each answer wears the face from the list. A session that its project connects has one model only.
  for(const {id,ai} of table){
    const url=model=>numbers(model).length?`url("${file(model,numberOf(model,"chat/"+id))}")`:"none";
    text+=`.conversation[data-chat="${id}"]{--face-codex:${url(ai||"codex")};--face-claude:${url(ai||"claude")}}\n`;
  }
  if(text!==written)sheet.replaceSync(written=text);
  for(const node of document.querySelectorAll(".portrait[data-face]"))[node.className,node.innerHTML]=shape(node.classList[1],node.dataset.face);
}
function update(){
  seat();dress();
  if(section?.isConnected)section.sync();
}
onLook(update);
dress();

// For whom one chooses comes first. Switching faces off is folded below, so nobody does it by accident.
function facePanel({id,title,who}){
  const root=document.createElement("section"),mine=who.toLowerCase(),key="chat/"+id,lone=table.find(t=>t.id===id)?.kind!=="controller";
  const models=Object.keys(titles).filter(model=>numbers(model).length);
  root.id="faces";
  const image=(model,n)=>`<img loading="lazy" alt="" src="${file(model,n)}">`;
  const tile=(model,n)=>`<div class="face-tile" data-model="${model}" data-n="${n}"><button type="button" data-switch>${image(model,n)}</button></div>`;
  root.innerHTML=!models.length?"<p>"+tr`Avatar list unavailable. Display unchanged. Reload the page.`+"</p>":`<div class="face-for">${face(who,key)}<div><b>${esc(title)}</b><small>${tr`Click a face to use it here only.`}${table.find(t=>t.id===id)?.ai?"":tr` For ${esc(titles[mine]||"")} on duty.`}</small></div><button type="button" class="soft" data-auto>${tr`Reset`}</button></div>
    <div class="face-grid face-pick">${numbers(mine).map(n=>`<div class="face-tile" data-n="${n}"><button type="button" data-give>${image(mine,n)}</button><small></small></div>`).join("")}</div>
    <p class="face-note" role="status"></p>`;
  // Which faces nobody gets. All models stand here, so it is built only when somebody asks for it.
  if(models.length)root.append(fold(tr`Turn off faces you do not like`,()=>{
    const off=document.createElement("div");
    off.className="face-off";
    off.innerHTML=`<small>${tr`Click to turn one off, click again to bring it back. No agent gets one that is off.`}</small>`+
      models.map(model=>`<h3>${titles[model]}</h3><div class="face-grid">${numbers(model).map(n=>tile(model,n)).join("")}</div>`).join("");
    requestAnimationFrame(root.sync);
    return off;
  }));
  const note=text=>{root.querySelector(".face-note").textContent=text;};
  // Who holds a face by choice, or as a controller.
  const holders=(model,n)=>{
    const faces=leaders(model);
    return table.filter(t=>(faces[t.id]??chosen(t.id,model))===n).map(t=>t.short||t.title);
  };
  const set=(n,more={})=>{
    save({...id==="host"?{lead:{[mine]:n}}:{leads:{[id+"/"+mine]:n}},...more});
    document.dispatchEvent(new CustomEvent("face",{detail:id}));
  };
  root.sync=()=>{
    if(!models.length)return;
    const own=chosen(id,mine),now=lone&&own===undefined&&plains[key]?undefined:numberOf(mine,key);
    root.querySelector("[data-auto]").style.visibility=own===undefined?"hidden":"";
    for(const node of root.querySelectorAll(".face-pick .face-tile")){
      const n=Number(node.dataset.n),others=holders(mine,n).filter(name=>name!==(table.find(t=>t.id===id)?.short||title));
      node.hidden=n!==now&&isOff(mine,n);
      node.firstChild.setAttribute("aria-pressed",n===now);
      node.firstChild.setAttribute("aria-label",tr`${titles[mine]} face ${n}`+(n===now?tr`, in use`:""));
      node.lastChild.textContent=n===now?tr`In use`:others.join(tr`, `);
    }
    for(const node of root.querySelectorAll(".face-off .face-tile")){
      const {model}=node.dataset,n=Number(node.dataset.n),on=!isOff(model,n)||holders(model,n).length>0,toggle=node.firstChild;
      toggle.setAttribute("aria-pressed",on);
      toggle.setAttribute("aria-label",tr`${titles[model]} face ${n}`+(on?"":tr`, off`));
      toggle.title=on?tr`Click to turn off`:tr`Click to bring back`;
    }
  };
  root.onclick=e=>{
    const b=e.target.closest("button"),node=b?.closest(".face-tile");
    if(!b)return;
    note("");
    if("auto" in b.dataset)set(null);
    else if("give" in b.dataset){const n=Number(node.dataset.n);set(n,{off:{[mine+"_"+n]:null}});}
    else{
      const {model}=node.dataset,n=Number(node.dataset.n),off=isOff(model,n),by=holders(model,n);
      if(!off&&by.length)return note(tr`${by.join(tr`, `)} uses this one. Pick another face there first, then turn it off.`);
      if(!off&&lead(model)===undefined&&String(pool(model))===String(n))return note(tr`${titles[model]} needs at least one face. Enable another first.`);
      save({off:{[model+"_"+n]:off?null:index.faces[model][n]}});
    }
    update();
  };
  root.sync();
  return section=root;
}

// Settings > Appearance. chat: {id,title,who}, the open conversation or else the controller of the workspace. helper() is the part of
// the character. Only the chosen tab is built.
export function looksPanel(s,name,chat,helper){
  const root=document.createElement("div"),parts={backgrounds:[tr`Wallpaper`,()=>backgroundPanel(s,name)],faces:[tr`Faces`,()=>facePanel(chat)],helper:[tr`Character`,helper]};
  root.id="looks";
  root.innerHTML=`<div class="look-tabs">${Object.entries(parts).map(([part,[title]])=>`<button type="button" data-part="${part}">${title}</button>`).join("")}</div>`;
  const show=part=>{
    open=part;
    root.replaceChildren(root.firstChild,parts[part][1]());
    for(const b of root.firstChild.children)b.setAttribute("aria-pressed",b.dataset.part===part);
  };
  root.firstChild.onclick=e=>{const part=e.target.dataset.part;if(part)show(part);};
  show(open);
  return root;
}
