// What the owner chose for backgrounds and avatars. The server keeps it, so every browser shows the same.
// localStorage holds the last copy for a quick first paint, and any change that has not reached the server yet.
import {api} from "./ui.js";

const KEY=document.documentElement.dataset.hub+"-backgrounds",PARTS=["picks","rooms","gone","off","lead","leads","seats"];
// shine is Brightness, open is Transparency. An earlier page saved them as light and clear, when an effect of the system overruled the slider. Those
// values were never a choice, so nothing reads them.
const blank=()=>({shine:100,open:85,daily:false,motion:true,picks:{},rooms:{},gone:{},off:{},lead:{},leads:{},seats:{}});
export const look=blank(),usual=blank();
// The pictures, and every face by model and number with a mark of its drawing.
export const index={defaults:{},pictures:[],faces:{}};
const listeners=[];
let unsent={},older=false,known=false,busy=null,revision=0;

const table=v=>v&&typeof v==="object"&&!Array.isArray(v)?v:{};
// An entry set to null is taken out.
function merge(into,change,keepNull=false){
  for(const [name,value] of Object.entries(change)){
    if(!PARTS.includes(name)){into[name]=value;continue;}
    into[name]={...into[name]};
    for(const [key,item] of Object.entries(value)){
      if(item===null&&!keepNull)delete into[name][key];
      else into[name][key]=item;
    }
  }
}
function keep(){
  // Closing during a second edit must keep the first, still unconfirmed edit too.
  const pending={...busy};
  merge(pending,unsent,true);
  try{localStorage.setItem(KEY,JSON.stringify({...look,index,unsent:pending,older}));}catch{/* Private window: the server still has it. */}
}
const tell=()=>listeners.forEach(fn=>fn());
export const onLook=fn=>listeners.push(fn);
// Before the server has answered, nothing may be decided for the owner.
export const answered=()=>known;

function adopt(choice){
  const before=JSON.stringify(look);
  Object.assign(look,blank(),choice);
  merge(look,unsent);
  return before!==JSON.stringify(look);
}
export function save(change){
  merge(look,change);
  merge(unsent,change,true);
  keep();send();
}
async function send(){
  if(busy||!known||!Object.keys(unsent).length)return;
  const change=unsent;
  let sent=false,refused=false;
  revision++;busy=change;unsent={};
  try{
    const {choice}=await api("look","POST",change);
    sent=true;
    if(adopt(choice))tell();
  }catch(error){
    // The server refuses a damaged value for good. Anything else goes out again when the page is next looked at.
    refused=error.status===400;
    if(!refused){
      const newer=unsent;
      unsent=change;merge(unsent,newer,true);
    }
  }
  busy=null;
  keep();
  if(sent)send();
  // Then this page shows what the server holds.
  if(refused)refresh();
}
async function refresh(){
  if(busy)return;
  const request=++revision;
  const [list,saved]=await Promise.allSettled([fetch("/img/bg/index.json").then(r=>r.ok?r.json():Promise.reject()),api("look")]);
  if(request!==revision)return;
  let changed=!known;
  if(list.status==="fulfilled"){
    const before=JSON.stringify(index);
    Object.assign(index,list.value);
    changed=before!==JSON.stringify(index)||changed;
  }
  if(saved.status==="fulfilled"){
    const {choice}=saved.value;
    // An earlier version kept the background in each browser. The first such browser hands its choice over.
    if(older&&!["daily","picks"].some(part=>part in choice)){
      const {daily,picks}=look;
      merge(unsent,{daily,picks},true);
    }
    older=false;known=true;
    changed=adopt(choice)||changed;
  }
  keep();
  if(changed)tell();
  send();
}
export async function startLook(){
  await refresh();
  document.addEventListener("visibilitychange",()=>{if(!document.hidden)refresh();});
}

try{
  const saved=JSON.parse(localStorage.getItem(KEY));
  if(saved&&typeof saved==="object"){
    for(const part of ["shine","open"])look[part]=Math.min(100,Math.max(0,Math.round(Number(saved[part]??look[part]))||0));
    look.daily=saved.daily===true;
    look.motion=saved.motion!==false;
    for(const part of PARTS)look[part]={...table(saved[part])};
    for(const [space,pick] of Object.entries(look.picks))if(typeof pick?.id!=="string"||!Number.isInteger(pick.day))delete look.picks[space];
    Object.assign(index,table(saved.index));
    unsent=table(saved.unsent);
    delete unsent.light;delete unsent.clear;
    older=saved.older??!("unsent" in saved);
  }
}catch{/* Private window or damaged value: the server's copy follows. */}
