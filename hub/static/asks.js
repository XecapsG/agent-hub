// Decisions: open questions and choices from `bin/hub ask`, and open decisions on the boards.
// Several can be answered first and sent together. Permission requests stay in their own dialog.
import {english,many,say,tr} from "./lang.js";
import {age,api,esc,when} from "./ui.js";
import {dictation} from "./dictation.js";
import * as prompts from "./prompts.js";
import {gallery} from "./pictures.js";

// Unsent answers survive another page, a refresh and a new version of this page.
const drafts=new Map(),store=document.documentElement.dataset.hub+"-decide";
try{for(const [key,draft] of JSON.parse(sessionStorage.getItem(store)||"[]"))drafts.set(key,draft);}catch{/* Start empty. */}
function keep(key,draft){
  if(draft.choice==null&&!draft.words.trim())drafts.delete(key);
  else drafts.set(key,draft);
  try{sessionStorage.setItem(store,JSON.stringify([...drafts]));}catch{/* Private window: kept until the refresh. */}
}
const microphone='<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" aria-hidden="true"><rect x="8.8" y="2.8" width="6.4" height="11.6" rx="3.2" fill="currentColor" fill-opacity=".17"/><path d="M5.3 11.2a6.7 6.7 0 0 0 13.4 0M12 17.9V21M9 21h6"/></svg>';
// The same dictation as in a chat, for one answer field. Its ticket comes from the host's gateway and only admits speech.
// `about`: the chat that asks. What belongs to a chat for Claude alone is put into English by Claude too.
let voice=null;
function gate(about){
  let ticket="";
  const post=(action,data,signal)=>fetch("/controller/"+action,{method:"POST",mode:"same-origin",redirect:"error",cache:"no-store",signal,
    headers:{"X-Hub":"1","Content-Type":"application/json"},body:JSON.stringify({...data,...data.text===undefined?{}:{about},target:"host"})});
  const renew=async()=>{
    try{const res=await post("status",{});ticket=res.ok?(await res.json()).ticket:"";}catch{ticket="";}
  };
  return {post,renew,ticket:()=>ticket};
}
// What the server wrote in English, and what the owner sends as it is after that failed once.
const written=new Set(),asSaid=new Set();
function speak(text,mic,hint,about){
  if(voice?.current()){const own=voice.mic===mic;voice.stop();if(own)return;hint(tr`The last recording is still finishing. Tap again to start.`);return;}
  if(!document.querySelector("#recording").hidden)return hint(tr`A chat is recording. Please finish that first.`);
  const way=gate(about);
  voice={mic,...dictation({text,mic,hint,controls(){},...way,turned:(_,words)=>written.add(words.trim())})};
  way.renew();
  voice.start();
}
// An answer that still holds Chinese goes out in English, as in a chat. A name in what is English already may stay Chinese.
async function inEnglish(words,about){
  if(asSaid.has(words)||!prompts.wanted([...written].reduce((rest,own)=>rest.replace(own,()=>""),words)))return words;
  const way=gate(about);
  try{
    await way.renew();
    const answer=await prompts.english(words,way.post,way.ticket());
    written.add(answer.trim());
    return answer;
  }catch(err){
    asSaid.add(words);
    throw err.name==="Error"?err:new Error(tr`It could not be put into English, so the Chinese stays. Click send again to send it as it is.`);
  }
}
const keyOf=item=>item.key||String(item.id);

export async function asksPage(body,{space,entry="",projects,name,agent,link,post,toast,count,native,openNative}){
  body.innerHTML=`<button type="button" class="dc-native soft" hidden></button><div class="dc-open"></div>
    <details class="rp-old dc-later" hidden><summary></summary><div></div></details>
    <details class="rp-old dc-done" hidden><summary></summary><div></div></details>
    <div class="dc-bar" hidden><span></span><button type="button" class="primary">${tr`Send all`}</button></div>`;
  const [open,later,done,bar,permits]=[".dc-open",".dc-later",".dc-done",".dc-bar",".dc-native"].map(s=>body.querySelector(s));
  let data,drawn="",sending=false;
  const mine=items=>items.filter(i=>!space||i.space===space);
  // What was put off is answered on its own, never together with the others.
  const ready=()=>[...mine(data.asked),...mine(data.boards)].filter(i=>!i.later).map(keyOf).filter(key=>drafts.has(key));
  const nodes=()=>body.querySelectorAll("[data-key]");

  const option=(draft,value,text,note="")=>`<button type="button" class="dc-option" data-choice="${value}" aria-pressed="${draft?.choice===value}"><span>${esc(text)}</span>${note?`<i>${note}</i>`:""}</button>`;
  // Quiet, and only a fact: nothing is closed by itself, and no answer is never a yes.
  const aged=item=>{const at=item.key?item.asked:item.at,days=at?Math.floor((Date.now()/1000-at)/86400):0;return days>=3?`<i class="dc-aged">${tr`open for ${days} days`}</i>`:"";};
  function card(item){
    const draft=drafts.get(keyOf(item)),late=item.until&&item.until<Date.now()/1000;
    return `<article class="rp-card dc-card${keyOf(item)===entry?" dc-wanted":""}" data-space="${item.space}" data-key="${esc(keyOf(item))}">
      <div class="rp-where"><b>${esc(name(item.space)+agent(item.seat))}</b><time title="${esc(when(item.key?item.asked||item.changed:item.at))}">${item.key?
        item.asked?tr`raised ${age(item.asked)}`:tr`this card changed ${age(item.changed)}`:tr`asked ${age(item.at)}`}</time></div>
      ${item.key?aged(item)&&`<div class="dc-tags">${aged(item)}</div>`:`<div class="dc-tags">${item.waits?`<i class="dc-now">${tr`Work is waiting`}</i>`:("<i>"+tr`No rush`+"</i>")}${item.costs?`<i class="dc-money">${tr`Costs money`} · ${esc(item.costs)}</i>`:""}${item.public?('<i class="dc-money">'+tr`Goes public on the internet`+"</i>"):""}${item.notes.at(-1)?.owner===false?('<i class="dc-told">'+tr`New note`+"</i>"):""}${aged(item)}</div>`}
      <h3>${esc(item.question)}</h3>
      ${item.waits?`<p class="dc-waits"><span class="ta-how">${tr`What is waiting`}</span>${esc(item.waits)}</p>`:""}
      ${item.until?`<p class="dc-until" data-late="${!!late}">${late?tr`Wanted by ${esc(when(item.until))}, which has passed. Nothing was decided for you. It is still waiting.`:tr`Best answered by ${esc(when(item.until))}`}</p>`:""}
      ${item.why?`<p><span class="ta-how">${tr`Why you need to decide`}</span>${esc(item.why)}</p>`:""}
      ${item.runs?.length?`<div class="dc-runs"><span class="ta-how">${tr`Paste into a terminal`}</span>${item.runs.map(run=>`<div><code>${esc(run)}</code><button type="button" class="soft" data-copy>${tr`Copy`}</button></div>`).join("")}</div>`:""}
      ${item.meanwhile?`<p><span class="ta-how">${tr`Until you answer`}</span>${esc(item.meanwhile)}</p>`:""}
      ${item.notes.map(n=>`<p class="dc-note"><span class="ta-how">${n.owner?tr`You asked`:tr`Note from the controller`} · ${esc(age(n.at))}</span>${esc(n.text)}</p>`).join("")}
      ${item.notes.at(-1)?.owner?`<p class="dc-until">${tr`Your words go to the chat. This stays open until the explanation arrives.`}</p>`:""}
      ${item.pictures?.length?"<div data-gallery></div>":""}
      ${item.key||item.options.length?`<div class="dc-options" role="group" aria-label="${tr`Pick one`}">${item.key?option(draft,0,tr`Never mind`):
        item.options.map((text,n)=>option(draft,n+1,text,item.recommend===n+1?tr`Recommended`:"")).join("")}</div>`:""}
      <div class="dc-words"><textarea rows="${item.options?.length?2:4}" maxlength="16000" aria-label="${tr`Write an answer or add something`}" placeholder="${item.options?.length?tr`Add a few words, or pick nothing and write your own answer`:tr`Write or say what you think. Several paragraphs are fine`}">${esc(draft?.words||"")}</textarea>
        <span class="dc-tongue"></span><button type="button" class="dc-mic" aria-pressed="false" aria-label="${tr`Voice input`}" title="${tr`Tap to start speaking, tap again to stop`}">${microphone}<span hidden></span></button></div>
      <small class="dc-hint" role="status"></small>
      <div class="rp-links">${item.tasks.map(t=>link(item.space,t)).join("")}<span class="dc-acts"><button type="button" class="dc-put">${item.later?tr`Move back up`:tr`Later`}</button><button type="button" class="dc-back" title="${tr`Send your words to the controller. This does not count as an answer`}">${tr`Ask first`}</button><button type="button" class="primary dc-send">${tr`Send this one`}</button></span></div></article>`;
  }
  function marks(){
    for(const node of nodes()){
      const draft=drafts.get(node.dataset.key);
      node.classList.toggle("dc-ready",!!draft);
      node.querySelector(".dc-send").disabled=sending||!draft;
      node.querySelector(".dc-put").disabled=sending;
      node.querySelector(".dc-back").disabled=sending||!draft?.words.trim();
      for(const b of node.querySelectorAll("[data-choice]"))b.setAttribute("aria-pressed",draft?.choice===Number(b.dataset.choice));
    }
    const n=ready().length;
    bar.hidden=!n;
    bar.firstElementChild.textContent=tr`${n} chosen, not sent yet`;
    bar.lastElementChild.disabled=sending;
  }
  function draw(){
    const asked=mine(data.asked).filter(i=>!i.later),boards=mine(data.boards).filter(i=>!i.later),put=[...mine(data.asked),...mine(data.boards)].filter(i=>i.later);
    const state=JSON.stringify([asked,boards,put,data.unread]);
    // Never take the field away while the owner types or speaks.
    if(state!==drawn&&!body.querySelector("textarea:focus,.dc-mic[aria-pressed=true]")){
      drawn=state;
      open.innerHTML=(asked.map(card).join("")||`<p class="empty">${tr`${space?projects[space]+(english?": ":" "):""}Nothing needs your decision right now. Questions and choices from controllers and agents show up here, so they never get stuck in a chat.`}</p>`)+
        (boards.length?`<h2 class="rp-day">${tr`From the task boards`} · ${boards.length}</h2><p class="ta-note">${tr`Projects marked these on their own boards. Some may no longer be waiting. An answer or “Never mind” only goes to that controller, who then updates the board.`}</p>${boards.map(card).join("")}`:"")+
        data.unread.filter(s=>!space||s===space).map(s=>`<p class="ta-note gold">${tr`The task board of ${esc(name(s))} cannot be read right now.`}</p>`).join("");
      later.hidden=!put.length;
      later.firstElementChild.textContent=`${tr`Later`} · ${put.length}`;
      later.lastElementChild.innerHTML=put.map(card).join("");
      for(const item of [...asked,...put])if(item.pictures?.length)
        body.querySelector(`[data-key="${item.id}"] [data-gallery]`).replaceWith(gallery("/asks/"+item.id,item.question,item.space,item.pictures));
      prompts.cardSwitches(body.querySelectorAll(".dc-tongue"));
    }
    marks();
    const settled=mine(data.decided),held=settled.filter(i=>i.state==="held");
    done.hidden=!settled.length;
    if(held.length)done.open=true;
    done.querySelector("summary").textContent=(tr`Decided`+" · "+settled.length+(held.length?tr`, ${held.length} can still be undone`:""));
    const place=i=>({chat:tr`You said it in the chat and the controller noted it here`,held:Date.now()/1000-i.decided<data.hold+6?tr`Sending now`:tr`The chat is not running. It goes out once it is back`,queued:tr`In the chat, waiting to be picked up`,delivered:tr`Delivered`})[i.state];
    done.lastElementChild.innerHTML=settled.map(i=>`<div class="dc-settled" data-space="${i.space}"><div><small>${esc(name(i.space)+agent(i.seat))} · ${esc(when(i.decided))} · ${place(i)}</small>
      <p>${esc(i.question)}</p><p class="dc-answer">${esc([i.choice,i.words].filter(Boolean).join(tr`. `))}</p></div>${["held","chat"].includes(i.state)?`<button type="button" class="soft" data-undo="${i.id}">${i.state==="held"?tr`Undo`:tr`That is not what I said`}</button>`:""}</div>`).join("");
  }
  async function load(){
    data=await api("asks");
    const all=[...data.asked,...data.boards].filter(i=>!i.later);
    count(Object.fromEntries(Object.keys(projects).map(s=>[s,all.filter(i=>i.space===s).length])));
    draw();
  }
  async function send(keys){
    if(sending||!keys.length)return;
    sending=true;marks();
    // The last spoken words belong to the answer.
    if(voice?.current())await voice.stop();
    try{
      for(const key of keys)await translate(key);
      const answers=keys.map(key=>{const {choice,words}=drafts.get(key),of=entryOf(key);return {[of===key?"key":"id"]:of,choice,words};});
      const {refused}=await post("host",{answers},"decide");
      for(const key of keys)keep(key,{choice:null,words:""});
      toast(refused.length?tr`${refused.length} ${many(refused.length,"was","were")} not sent: ${say(refused[0].reason)}`:tr`${keys.length} sent. You can undo ${many(keys.length,"it","them")} under “Decided” for ${data.hold} seconds.`);
    }catch(err){toast(err.message||tr`No confirmation that it was sent. Check under “Decided”.`);}
    sending=false;
    document.activeElement?.blur?.();
    await load().catch(err=>toast(err.message));
  }
  const change=(node,fields)=>{
    const key=node.dataset.key;
    keep(key,{choice:null,words:"",...drafts.get(key),...fields});marks();
  };
  const entryOf=key=>key.length===64?key:Number(key);
  async function translate(key){
    const draft=drafts.get(key),node=[...nodes()].find(n=>n.dataset.key===key);
    if(!draft?.words.trim()||!node)return;
    const words=await inEnglish(draft.words,node.dataset.space);
    if(words===draft.words)return;
    node.querySelector("textarea").value=words;
    keep(key,{...draft,words});
  }
  async function tell(key,fields,said){
    if(sending)return;
    sending=true;marks();
    try{
      if(voice?.current())await voice.stop();
      if("question" in fields){await translate(key);fields.question=drafts.get(key)?.words||"";}
      await post("host",{entry:entryOf(key),...fields},"decide");
      // The words were a question, so they and the choice beside them are no answer any more.
      if("question" in fields)keep(key,{choice:null,words:""});
      toast(said);
    }catch(err){toast(err.message);}
    sending=false;
    document.activeElement?.blur?.();
    await load().catch(err=>toast(err.message));
  }
  async function copy(button){
    const code=button.previousElementSibling;
    try{await navigator.clipboard.writeText(code.textContent);button.textContent=tr`Copied`;}
    catch{getSelection().selectAllChildren(code);button.textContent=tr`Please copy it by hand`;}
    setTimeout(()=>{button.textContent=tr`Copy`;},2500);
  }
  body.addEventListener("click",e=>{
    if(e.target.closest("[data-copy]"))return copy(e.target.closest("[data-copy]"));
    const node=e.target.closest("[data-key]"),pick=e.target.closest("[data-choice]");
    const mic=e.target.closest(".dc-mic");
    if(mic)speak(node.querySelector("textarea"),mic,words=>{node.querySelector(".dc-hint").textContent=words;},node.dataset.space);
    else if(pick)change(node,{choice:pick.getAttribute("aria-pressed")==="true"?null:Number(pick.dataset.choice)});
    else if(e.target.closest(".dc-send"))send([node.dataset.key]);
    else if(e.target.closest(".dc-back"))tell(node.dataset.key,{question:""},tr`Sent to the controller. This stays open, and the explanation will be added here.`);
    else if(e.target.closest(".dc-put")){
      const put=!node.closest(".dc-later");
      tell(node.dataset.key,{later:put},put?tr`Moved down. Nothing was answered for you.`:tr`Moved back up.`);
    }
  });
  // Dictated words arrive in an event that does not bubble, so listen on the way down.
  body.addEventListener("input",e=>{if(e.target.matches("textarea"))change(e.target.closest("[data-key]"),{words:e.target.value});},true);
  bar.lastElementChild.onclick=()=>send(ready());
  done.addEventListener("click",async e=>{
    const button=e.target.closest("[data-undo]");
    if(!button)return;
    button.disabled=true;
    const item=data.decided.find(i=>i.id===Number(button.dataset.undo));
    try{await post("host",{undo:item.id},"decide");toast(item.state==="chat"?tr`Moved back up. The controller will be told.`:tr`Undone. It is back at the top.`);}
    catch(err){toast(err.message);}
    await load().catch(err=>toast(err.message));
  });
  const requests=()=>{
    const n=native();
    permits.hidden=!n;
    permits.textContent=tr`${n} permission ${many(n,"request","requests")} to handle separately →`;
  };
  permits.onclick=openNative;
  requests();
  await load();
  // Decide on a task leads to one question. The page is on screen by the next frame.
  const wanted=entry&&body.querySelector(".dc-wanted");
  if(wanted){later.open=later.contains(wanted);requestAnimationFrame(()=>wanted.scrollIntoView({block:"start"}));}
  else if(entry)toast(tr`This question was already answered, or the controller took it back.`);
  let beat=0;
  const timer=setInterval(()=>{
    if(!body.isConnected){
      // Leaving the page ends the recording. What was said stays in the draft.
      if(voice?.current()&&body.contains(voice.mic))voice.stop();
      return clearInterval(timer);
    }
    if(++beat%6)return;
    requests();
    if(!document.hidden&&!sending)load().catch(()=>{/* Keep what is shown. */});
  },1000);
}
