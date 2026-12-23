// The mode for speaking Chinese to English-speaking AIs: what the owner says or types in Chinese goes out as the English prompt that they meant. controller/english.py writes it.
// `prompts` of the settings offers it: "en" starts with it on, "as-said" with it off. The choice stays in this browser.
import {tr} from "./lang.js";
const KEY=document.documentElement.dataset.hub+"-english",HAN=/[\u3400-\u9fff]/,shown=new Set();
const offered=document.documentElement.dataset.prompts;
let on=offered==="en";
try{on=(localStorage.getItem(KEY)||offered)==="en";}catch{/* Private window: the setting of the server. */}
// Chinese always, and English that was spoken once it is a sentence. The server looks again.
export const wanted=(text,spoken=false)=>!!offered&&on&&(HAN.test(text)||spoken&&text.trim().split(/\s+/).length>=5);
export const state=()=>!offered?"none":on?"on":"off";
export const chinese=text=>HAN.test(text);
// The server starts with it on, and here it is switched off: the page says so once something Chinese stands in the draft.
export const off=text=>offered==="en"&&!on&&HAN.test(text);
function paint(button){
  button.setAttribute("aria-pressed",on);
  button.textContent=on?tr`ZH→EN`:tr`As said`;
  button.title=on?tr`Chinese goes out as an English prompt. Click to send your own words`:tr`Your own words go out. Click to send Chinese as an English prompt`;
  button.setAttribute("aria-label",tr`Turn Chinese into an English prompt`);
}
export function promptSwitch(){
  if(!offered)return [];
  const button=document.createElement("button");
  button.type="button";
  button.className="tongue";
  button.onclick=()=>{
    on=!on;
    try{localStorage.setItem(KEY,on?"en":"as-said");}catch{/* It holds until the page is loaded again. */}
    for(const one of shown)paint(one);
  };
  shown.add(button);
  paint(button);
  return [button];
}
// The cards of the decisions are drawn anew each time. A chat keeps its switch while another page is shown.
export function cardSwitches(places){
  for(const old of shown)if(old.dataset.card)shown.delete(old);
  for(const place of places){
    const buttons=promptSwitch();
    for(const button of buttons)button.dataset.card="1";
    place.replaceWith(...buttons);
  }
}
// The page and the small window of the program are two windows with one choice.
addEventListener("storage",e=>{
  if(e.key!==KEY||!e.newValue)return;
  on=e.newValue==="en";
  for(const one of shown)paint(one);
});
// The English of a text, or an Error with words for the owner. What was spoken is polished when it is English already.
export async function english(text,post,ticket,signal,spoken=false){
  const answer=await post("voice",{ticket,text,...spoken?{spoken:"yes"}:{}},signal),data=await answer.json().catch(()=>({}));
  if(!answer.ok||typeof data.text!=="string")throw Object.assign(new Error(tr`It could not be put into English, so the Chinese stays. Click send again to send it as it is.`),{expired:answer.status===409});
  return data.text;
}
