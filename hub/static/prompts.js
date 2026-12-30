// The mode for speaking Chinese to English-speaking AIs: what the owner says or types in Chinese goes out as the English prompt that they meant. controller/english.py writes it.
// `prompts` of the settings offers it: "en" starts with it on, "as-said" with it off. The choice stays in this browser.
// Every field whose text goes to an AI uses promptSwitch(), tongue() and, outside the chats, gate().
import {say,tr} from "./lang.js";
import {asIs,chineseView} from "./shown.js";
const KEY=document.documentElement.dataset.hub+"-english",AT=KEY+"-at",HAN=/[\u3400-\u9fff]/,shown=new Set();
const offered=document.documentElement.dataset.prompts;
// `touched`: when the switch was used last. Words that were taken back before that are no longer held back.
let on=offered==="en",touched=0;
function recall(){
  try{
    // Apply a switch to original words once per browser. Never turn on translation over a local opt-out.
    const given=KEY+"-given";
    if(offered&&localStorage.getItem(given)!==offered){
      if(offered==="as-said"&&localStorage.getItem(KEY)==="en")localStorage.setItem(KEY,offered);
      localStorage.setItem(given,offered);
    }
    on=(localStorage.getItem(KEY)||offered)==="en";
    touched=Number(localStorage.getItem(AT))||0;
  }catch{/* Private window: the setting of the server. */}
}
recall();
// Keep a choice until the next switch, even if the device clock moves back.
export const afterSwitch=()=>touched+1;
// Chinese always, and English that was spoken once it is a sentence. The server looks again.
const wanted=(text,spoken=false)=>!!offered&&on&&(HAN.test(text)||spoken&&text.trim().split(/\s+/).length>=5);
export const state=()=>!offered?"none":on?"on":"off";
export const chinese=text=>HAN.test(text);
// The server starts with it on, and here it is switched off: the page says so once something Chinese stands in the draft.
export const off=(text,about)=>offered==="en"&&!on&&HAN.test(text)&&!asIs(about);
function paint(button){
  button.setAttribute("aria-pressed",on);
  button.textContent=on?tr`ZH→EN`:tr`My words`;
  button.title=on?tr`Chinese goes out as an English prompt. Click to send your own words`:tr`Your own words go out. Click to send Chinese as an English prompt`;
  button.setAttribute("aria-label",tr`Turn Chinese into an English prompt`);
}
// Cards and forms are drawn anew each time, and a chat keeps its switch while another page is shown. So only what is gone is forgotten.
function paintAll(){
  for(const one of shown){const button=one.deref();if(button)paint(button);else shown.delete(one);}
}
// `about`: the chat that the field is for. Some are kept as they are, see asIs().
export function promptSwitch(about){
  if(!offered||asIs(about))return [];
  const button=document.createElement("button");
  button.type="button";
  button.className="tongue";
  button.onclick=()=>{
    on=!on;
    touched=Math.max(Date.now(),afterSwitch());
    try{localStorage.setItem(AT,touched);localStorage.setItem(KEY,on?"en":"as-said");}catch{/* It holds until the page is loaded again. */}
    paintAll();
  };
  shown.add(new WeakRef(button));
  paint(button);
  return [button];
}
// The page and the small window of the program are two windows with one choice.
addEventListener("storage",e=>{
  if(e.key!==KEY||!e.newValue)return;
  recall();
  paintAll();
});

// The way to the server for a field outside the chats. Its ticket only admits speech and English.
// `about`: the chat that the words are for, also when they go by the gateway of another one. The server refuses words without it, because what
// only Claude may read is put into English by Claude too.
export function gate(about,target="host",consult=false){
  let ticket="";
  const post=(action,data,signal)=>fetch("/controller/"+action,{method:"POST",mode:"same-origin",redirect:"error",cache:"no-store",signal,
    headers:{"X-Hub":"1","Content-Type":"application/json"},body:JSON.stringify({...data,target})});
  const renew=async()=>{
    try{const res=await post(consult?"consult":"status",consult?{op:"ticket"}:{voice:about},AbortSignal.timeout?.(15000));ticket=res.ok?(await res.json()).ticket:"";}catch{ticket="";}
  };
  return {post,renew,about,ticket:()=>ticket};
}

// The English of a text, or an Error with words for the owner. What was spoken is polished when it is English already.
// A busy translator, an old ticket and a Hub that is starting again are no failure: the page asks again after these pauses.
const PAUSES=[0,1000,2000,4000,6000],WAIT=70000;
export async function english(text,{post,ticket,renew,about},signal,spoken=false){
  signal?.throwIfAborted();
  const own=new AbortController(),fail=(msg,away)=>Object.assign(new Error(msg||tr`Translation failed. Chinese kept. Try translating again.`),{away});
  let late=false;
  const stop=()=>own.abort(signal.reason);
  signal?.addEventListener("abort",stop,{once:true});
  const clock=setTimeout(()=>{late=true;own.abort();},WAIT);
  try{
    if(!ticket())await renew();
    for(let n=0;;n++){
      signal?.throwIfAborted();
      if(late)throw fail("",true);
      let answer,data={};
      try{
        answer=await post("voice",{ticket:ticket(),text,about,...spoken?{spoken:"yes"}:{}},own.signal);
        data=await answer.json().catch(()=>({}));
      }catch(err){if(signal?.aborted)throw err;}
      signal?.throwIfAborted();
      if(answer?.ok&&typeof data.text==="string")return data.text;
      if(late||n===PAUSES.length||answer&&![409,429,502].includes(answer.status))
        throw fail(answer?.status===400&&say(data?.error,tr`Translation failed. Chinese kept. Try translating again.`),late||!answer);
      await new Promise(resolve=>{
        const pause=setTimeout(()=>{own.signal.removeEventListener("abort",wake);resolve();},PAUSES[n]);
        const wake=()=>{clearTimeout(pause);resolve();};
        own.signal.addEventListener("abort",wake,{once:true});
      });
      signal?.throwIfAborted();
      if(late)throw fail("",true);
      if(answer?.status!==429)await renew();
    }
  }finally{
    clearTimeout(clock);
    signal?.removeEventListener("abort",stop);
  }
}

// One field whose text goes to an AI. `kept` is plain data that a draft can store: `pairs` of the owner's words and their English, `own`: when
// the owner took their words back, `failed`: the text that nobody could put into English. All of it ends when the field is empty again.
const fresh=()=>({pairs:[],own:0,failed:"",failedAt:0}),fields=new WeakMap();
const usable=k=>Array.isArray(k?.pairs)&&k.pairs.every(p=>Array.isArray(p)&&p.length===2&&p.every(t=>t&&typeof t==="string"));
// In a page in Chinese both stand side by side, and a short part may stand inside a longer one. So the longest is set first, and nothing is set twice.
const parts=(pairs,own)=>pairs.flatMap(([said,words],n)=>[[words,1,n],...own?[[said,0,n]]:[]]).sort((a,b)=>b[0].length-a[0].length||b[1]-a[1]||b[2]-a[2]);
function set(value,pairs,want){
  // Keep matched indices separate from text. A digit can itself be a translation.
  const chunks=[value];
  for(const [part,,n] of parts(pairs,true)){
    const i=chunks.findIndex(s=>typeof s==="string"&&s.includes(part));
    if(i<0)continue;
    const s=chunks[i],at=s.indexOf(part);
    chunks.splice(i,1,s.slice(0,at),n,s.slice(at+part.length));
  }
  return chunks.map(s=>typeof s==="string"?s:pairs[s][want]).join("");
}
// Words of a draft with every English part turned back into what the owner said.
export const unturned=(value,pairs=[])=>chineseView?set(value,pairs,0):pairs.reduceRight((all,[own,words])=>
  // Undo successive edits in reverse order, shielding a longer original already restored.
  own.includes(words)?set(all,[[own,words]],0):all.replace(words,()=>own),value);
export function tongue({text,swap,kept,changed=()=>{},hint=()=>{},...way}){
  const data={...fresh(),...usable(kept)?kept:{}};
  const plain=asIs(way.about);
  let coming=null;  // The English of what was just dictated, while it is being written.
  let heard=false;
  const held=()=>data.own>touched;
  const skipped=v=>!!data.failed&&data.failed===v&&(!data.failedAt||data.failedAt>touched);
  const back=value=>unturned(value,data.pairs);
  // In a page in English one part is made from the other.
  const forth=value=>chineseView?set(value,data.pairs,1):data.pairs.reduce((all,[own,words])=>all.replace(own,()=>words),value);
  function offer(){
    const translated=back(text.value)!==text.value;
    const none=!translated&&(plain||forth(text.value)===text.value||edited(text.value)),label=translated?tr`Back to my own words`:tr`Use the English`;
    // It runs for every letter, and even the same words written again cost a phone a tenth of a second in a long chat.
    if(swap.hidden!==none)swap.hidden=none;
    if(swap.textContent!==label)swap.textContent=label;
  }
  const long=words=>{if(words.length>text.maxLength)throw new Error(tr`Translation exceeds ${text.maxLength} characters. Nothing inserted. Shorten the original.`);};
  function put(value){
    long(value);
    text.value=value;
    text.dispatchEvent(new Event("input"));
  }
  const turned=(own,words)=>{
    own=own.trim();words=words.trim();
    // A reopened field may still have the same list as this one.
    if(own!==words)data.pairs=[...data.pairs,[own,words]];
    offer();
    changed();
  };
  text.addEventListener("input",()=>{if(!text.value){Object.assign(data,fresh());heard=false;}offer();changed();});
  swap.onclick=()=>{
    if(text.readOnly)return;
    const own=back(text.value),translated=own!==text.value;
    try{put(translated?own:forth(text.value));}catch(err){return hint(err.message);}
    data.own=translated&&!chineseView?afterSwitch():0;  // Taken back on purpose, so it stays as it is until it is sent or the switch is used.
    changed();
    text.focus();
  };
  // A page in Chinese keeps the words as they were said. Their English is made meanwhile, waits in `pairs` and goes out on sending.
  function prepare(said){
    heard=true;
    const before=coming?.done,one=coming={said:said=said.trim(),done:english(said,way,undefined,true).then(words=>{if(text.value.includes(said))turned(said,words);})
      .catch(()=>{/* Sending asks once more. */}).then(()=>before).then(()=>{if(coming===one)coming=null;})};
  }
  const use=()=>chineseView&&!plain&&!!offered&&on&&!held()&&!skipped(text.value.trim());
  // What of the draft has no English yet. Strip English before own words, so an appended "(Original words: ...)" is removed whole.
  const rest=value=>parts(data.pairs,chineseView).reduce((all,[part])=>all.replace(part,()=>"\0"),value).replaceAll("\0"," ");
  // Something was written beside words that have their English already: "200" became "2000". Then the English no longer belongs to the draft.
  const edited=value=>chineseView&&forth(value)!==value&&!!rest(value).trim();
  const field={kept:data,offer,turned,prepare,
    // What goes out: the draft, in a page in Chinese with the English in the place of the owner's words.
    words:()=>use()?forth(text.value):text.value,
    wanted:(value,spoken)=>!plain&&!held()&&wanted(value,spoken),
    // What the owner said, when the text that goes out is not that.
    said(){const own=back(text.value).trim();return own===field.words().trim()?undefined:own.slice(0,text.maxLength);},
    // Before sending: what is still Chinese becomes English. A name may stay Chinese in what is English already.
    async ready(){
      const locked=text.readOnly;
      if(coming&&use()&&text.value.includes(coming.said)){
        text.readOnly=true;
        hint(tr`Putting it into English…`);
        await coming.done;
        hint("");
        text.readOnly=locked;
      }
      const own=text.value.trim();
      if(!own||skipped(own))return;
      const done=!(use()&&edited(own))&&!field.wanted(rest(own),heard&&!chinese(own));
      if(done&&field.words().length<=text.maxLength)return;
      text.readOnly=true;
      hint(tr`Putting it into English…`);
      try{
        if(done)long(field.words());
        const words=await english(text.value.trimEnd(),way,undefined,heard);
        if(!on){hint("");return;}  // The owner chose the original while the reply was on its way.
        if(chineseView){
          long(words);
          data.pairs=[];
        }else put(words);
        data.failed="";data.failedAt=0;
        turned(own,words);
        hint("");
      }catch(err){
        hint("");
        if(err.away)throw err;  // Without a network nothing goes out, neither like this nor like that.
        data.failed=own;data.failedAt=afterSwitch();  // The next click sends it as it is.
        changed();
        throw new Error(tr`Translation failed. Original not sent. Check the draft. Sending again uses your own words.`);
      }finally{text.readOnly=locked;}
    },
    restore(json){
      try{const old=JSON.parse(json);if(usable(old))Object.assign(data,fresh(),old);}catch{/* Without it the draft is only a text. */}
      offer();
    }};
  fields.set(text,field);
  offer();
  return field;
}
export const tongueOf=text=>fields.get(text);
