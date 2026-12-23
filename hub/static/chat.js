import {say,tr} from "./lang.js";
import {stream} from "./lane.js";
import {api} from "./ui.js";
import {agentFor,linkFor,observeSession,paintSessions} from "./rules.js";
import {timeline} from "./timeline.js";
import {dictation} from "./dictation.js";
import * as prompts from "./prompts.js";
import {attachment,preview,picker} from "./media.js";
import {showPictures,thumbs} from "./thumbs.js";
import {sender} from "./uploads.js";
import {decisions} from "./attention.js";
import {targets} from "./targets.js";
import {onlyNames} from "./floating.js";
import {dutyLine,writer} from "./shift.js";
const names=Object.fromEntries(targets.map(t=>[t.id,t.name]));
const chats=new Map(), bar=document.querySelector("#recording");
let recording=null;
let elapsedTimer;
// The name belongs to the seat. Which AI holds it shows in the avatar and in the model choice.
function makeChat({id:target,name,kind,about,ai}){
const route=target==="host"?"#chat":"#chat/"+target, agent=kind==="agent";
const panel = document.createElement("div");
panel.className = "conversation";
panel.dataset.chat = target;
panel.innerHTML = `
  <div class="chat-head" hidden>
    <img src="/img/codex_idle.webp" alt="" width="64" height="64">
    <div><h2></h2><small id="presence" role="status"></small></div>
    <button id="check" type="button" hidden>${tr`Retry`}</button>
  </div>
  <div class="dialogue" tabindex="0" role="log" aria-label="${tr`Controller chat`}">
    <button type="button" id="earlier" hidden>${tr`Load earlier messages ↑`}</button>
    <div class="welcome">
      <img src="/img/codex_wave.webp" alt="" width="128" height="128">
      <h2></h2>
      <p>${tr`Loading the chat…`}</p>
      <div class="suggestions"><button>${tr`Check the server’s health`}</button><button>${tr`Show open to-dos`}</button></div>
    </div>
  </div>
  <button id="latest" type="button" hidden>${tr`Back to latest ↓`}</button>
  <p class="chat-away" role="status" hidden></p>
  <div class="chat-tip"><small class="voice-time" hidden></small><small class="chat-info" role="status"></small><button type="button" class="chat-swap" hidden></button></div>
  <form class="composer">
    <div class="choices">
      <label>${tr`Model`}<select id="model"><option value="">${tr`Keep as is`}</option></select></label>
      <label>${tr`Reasoning effort`}<select id="effort"><option value="">${tr`Keep as is`}</option></select></label>
    </div>
    <div class="review-mode" hidden>
      <label>${tr`Picture size`} <select class="review-scale">
        <option value="512">${tr`Overview`} · 512 px</option>
        <option value="1024">${tr`Closer look`} · 1024 px</option>
        <option value="2048">${tr`High resolution`} · 2048 px</option>
      </select></label>
      <small>${tr`For small print, measurements and final checks, send the original or a full-size crop.`}</small>
    </div>
    <div class="attachment-tray"></div>
    <textarea aria-label="${tr`Message the controller`}" maxlength="16000" rows="3" placeholder="${tr`Type or speak, check it, then send…`}"></textarea>
    <div class="compose-actions">
      <button type="button" id="mic" aria-pressed="false" disabled title="${tr`Tap to start speaking, tap again to stop. Chinese and English both work, and speech is recognized on your own server.`}">
        <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" aria-hidden="true"><rect x="8.8" y="2.8" width="6.4" height="11.6" rx="3.2" fill="currentColor" fill-opacity=".17"/><path d="M5.3 11.2a6.7 6.7 0 0 0 13.4 0M12 17.9V21M9 21h6"/></svg>
        <span>${tr`Voice input`}</span>
      </button>
      <input type="file" multiple hidden>
      <button type="button" class="choose-image" title="${tr`Any format, up to 500 MB each. You can also drag files in or paste them`}" disabled>${tr`+ File`}</button>
      <label class="original" title="${tr`Keep the original file of this picture, with its camera data`}"><input type="checkbox">${tr`Original`}</label>
      <small>${tr`⌘ / Ctrl + Enter to send`}</small>
      <button type="submit" class="primary" disabled>${tr`Send ↑`}</button>
    </div>
  </form>`;
const $ = selector => panel.querySelector(selector);
const text = $("textarea"), send = $("button[type=submit]"), mic = $("#mic");
$(".chat-head h2").textContent=name;
text.setAttribute("aria-label",tr`Message ${name}`);
text.placeholder=(tr`To ${name}`+" · "+tr`Type or speak…`);
$("#presence").textContent=tr`Connecting to ${name}…`;
$(".welcome h2").textContent=tr`Chat with ${name}`;
$(".dialogue").setAttribute("aria-label",tr`Chat with ${name}`);
if(target!=="host"){
  $(".suggestions").remove();
  $(".welcome p").textContent=tr`Syncing ${name}…`;
}
const decisionsForChat=decisions(target,name,post,value=>{
  if(text.readOnly || text.value.length+value.length+1>text.maxLength)return false;
  text.value+=(text.value?"\n":"")+value;
  controls();
  location.hash=route;
  return true;
});
const log = $(".dialogue"), model = $("#model"), effort = $("#effort");
const levels = {none:tr`Close`,minimal:tr`Minimal`,low:tr`Low`,medium:tr`Medium`,high:tr`High`,xhigh:tr`Very high`,max:tr`Max`};
let hintTimer;
const hint = (msg,brief=false) => {
  clearTimeout(hintTimer);
  $(".chat-info").textContent = msg;
  if(brief)hintTimer=setTimeout(()=>{$(".chat-info").textContent="";},5000);
};
// A session of the project itself may be away. Its messages wait, and the page says so.
const away=()=>ai&&!linkFor(target).there;
function presence(){
  if(!ai)return;
  const box=$(".chat-away"),{link}=linkFor(target);
  box.hidden=!away()||!ticket;
  box.textContent=link==="offline"?tr`It is offline. What you send is kept and delivered once it is back.`:tr`It may be offline. What you send is kept and delivered once it is back.`;
}
document.addEventListener("workstatus",presence);
const app=()=>agentFor(target)==="Claude"?tr`the Claude app`:tr`the Codex app`;
// The Codex seat does not know a repeated send.
const offline = agentFor(target)==="Claude"||ai?tr`No reply, so it is unclear whether it arrived. Just send again. It will not arrive twice.`:tr`Could not confirm that it was sent. Please check in ${app()}, so it is not sent twice.`;
const earlier=$("#earlier"), small=thumbs(log,bring,(file,label)=>attachment(file,()=>openFile(file,[{file,label}]),label)), feed=timeline(log,earlier,openFile,by=>writer(by,name,duty.offered()),small);
// Another controller has other models and another state, so the page asks for all of it again.
const duty=dutyLine(target,$("form"),hint,()=>{disconnect();check();},()=>feed.rename());
function identify(){
  const before=panel.dataset.agent;
  panel.dataset.agent=agentFor(target);
  if(before&&before!==panel.dataset.agent)document.dispatchEvent(new CustomEvent("holder",{detail:target}));
}
identify();
const images=picker($("form"),panel,hint,controls,sender(target,()=>ticket),name);
let supportsImages=false, lazy=false, hydrated=false, background=false, fetching=false;
async function bring(file,signal,small){
  return ticket && !stale?post("asset",{ticket,key:file.key,...(small?{small}:{})},signal):null;
}
async function openFile(file,pictures){
  if(!ticket || stale){hint(tr`Connect to ${name} first.`);return;}
  const whole=async(one,signal)=>{const response=await bring(one,signal);return response?.ok?response.blob():response?.json();};
  if(pictures)return showPictures(pictures,pictures.findIndex(p=>p.file===file),whole,small.known);
  return preview(file,signal=>whole(file,signal));
}
const welcome=$(".welcome"), welcomeTitle=$(".welcome h2"), welcomeText=$(".welcome p");
// What this draft said before it was put into English, part by part: [Chinese, English, which of them the draft shows].
let spoken=[],asSaid="";
const swap=$(".chat-swap");
function offer(){
  const last=spoken.at(-1);
  swap.hidden=!last||!text.value.includes(last[last[2]]);
  if(last)swap.textContent=last[2]?tr`Back to my own words`:tr`Use the English`;
}
const turned=(said,words)=>{spoken.push([said.trim(),words.trim(),1]);offer();};
swap.onclick=()=>{
  const last=spoken.at(-1),old=last[last[2]],at=text.value.lastIndexOf(old);
  if(at<0||text.readOnly)return;
  last[2]=1-last[2];
  text.setRangeText(last[last[2]],at,at+old.length,"end");
  asSaid=last[2]?"":text.value;  // Taken back on purpose, so it goes out as it stands.
  text.dispatchEvent(new Event("input"));
  text.focus();
};
const voice=dictation({text,mic,hint,controls,post,ticket:()=>ticket,renew:()=>check(),turned});
let models={}, ready=false, activeTurn="", sending=false, ticket="", binding, boot, timer, checking=false, checked=Promise.resolve(), queued=false;
// A Claude seat keeps one saved choice. The Codex app takes a choice per message instead.
let standing=false,waiting=false;
let canSteer=false, observer, retry, currentModel="", currentEffort="", customized=false, stale=false;
const visible=()=>!document.hidden;
function updateRecording(){
  if(voice.current()){
    if(recording!==target){
      const start=Date.now();
      const tick=()=>{
        const seconds=Math.floor((Date.now()-start)/1000);
        const duration=Math.floor(seconds/60)+":"+String(seconds%60).padStart(2,"0");
        $(".voice-time").textContent=tr`Recording ${duration}`;
        bar.querySelector("span").textContent=name+" · "+(voice.listening()?tr`Recording ${duration}`:tr`Turning on the microphone`);
      };
      $(".voice-time").hidden=false;
      tick();
      elapsedTimer=setInterval(tick,1000);
    }
    recording=target;
    bar.hidden=false;
    bar.querySelector("a").href=route;
    bar.querySelector("button").onclick=()=>voice.stop();
  }else if(recording===target){
    clearInterval(elapsedTimer);
    $(".voice-time").hidden=true;
    bar.hidden=true;
    recording=null;
  }
}

function controls(){
  updateRecording();
  const busy=!!activeTurn;
  images.update(supportsImages && !stale,sending);
  const draftReady=voice.current()?voice.listening():!!text.value.trim()||images.has();
  // A click during the short connection check counts: submit() waits for the result.
  send.disabled=images.undecided() || images.loading() || sending || queued || !draftReady || (!checking && (!ticket || (!ready && !busy)));
  send.textContent=sending?tr`Sending…`:tr`Send ↑`;
  send.title=busy?tr`Add to the task in progress`:tr`Send message`;
  model.disabled=sending || !ready && !standing || !Object.keys(models).length;
  effort.disabled=model.disabled || !model.value || effort.options.length<2;
  mic.disabled=sending || (!voice.current() && (!ticket || stale));
  $("#check").disabled=sending || checking;
  // The draft stays editable while speaking. The owner's own edits win.
  text.readOnly=sending;
}
function updateLevels(selected=""){
  const opts=models[model.value]?.levels||[];
  effort.replaceChildren(...(standing?[]:[new Option(model.value?tr`Default`:tr`Keep as is`,"")]),
    ...opts.map(id=>new Option(levels[id]||id,id)));
  if(opts.includes(selected))effort.value=selected;
  controls();
}
function settings(){
  if(customized)return;
  model.value=Object.hasOwn(models,currentModel)?currentModel:"";
  updateLevels(currentEffort);
  const badge=panel.querySelector(".receiver>span:not(.portrait)");
  if(standing && badge)badge.textContent=(models[currentModel]?.label||"Claude")+" · "+(levels[currentEffort]||currentEffort);
}
function current(data){
  duty(data.duty);
  if(!data.standing)return false;
  const changed=!standing || currentModel!==data.model || currentEffort!==data.effort;
  standing=true;
  currentModel=data.model;
  currentEffort=data.effort;
  if(waiting && !data.waiting)hint(tr`The new model settings are active. The chat goes on where it was.`,true);
  waiting=data.waiting;
  if(changed)settings();
  return true;
}
async function choose(){
  const picked=[model.value,effort.value||currentEffort];
  model.disabled=effort.disabled=true;
  try{
    const saved=await api("engine","POST",{space:target,model:picked[0],effort:picked[1]});
    current({...saved,standing:true});
    settings();
    hint(tr`Changed to ${models[saved.model].label}`+" · "+tr`${levels[saved.effort]}.${saved.waiting?tr` It switches once the current work is done, and the chat is kept.`:""}`);
  }catch(err){hint(err.message);settings();}
  controls();
}
// One line over the conversation: while work goes on, or when the connection has not come back by itself for a while.
const head=$(".chat-head"), again=$("#check"), PATIENCE=6000;
let broken=0;
const admit=()=>{head.hidden=again.hidden=false;};
function line(offline){
  if(offline && broken && !stale)return;
  clearTimeout(broken);
  broken=0;
  head.hidden=offline || ready;
  again.hidden=true;
  if(offline)stale?admit():broken=setTimeout(admit,PATIENCE);
}
function state(given, turn){
  const value=say(given);
  activeTurn=canSteer && value==="active" && turn?turn:"";
  ready=value==="idle";
  const offline=!ready && value!=="active";
  if(offline)observeSession(target,{state:"offline"});
  $("#presence").textContent=ready?linkFor(target)?.text||(tr`Connected`+" · "+tr`in sync with the app`):activeTurn?tr`Working. You can add something any time`:value==="active"?tr`Checking the task. You can start a draft`:value;
  $("#presence").dataset.state=offline?"offline":ready?"ready":"busy";
  line(offline);
  if(!welcome.hidden){
    welcomeTitle.textContent=offline?tr`Could not connect to ${name}`:tr`Chat with ${name}`;
    welcomeText.textContent=offline?value+(stale?"":(" "+tr`It reconnects by itself.`)):tr`Loading the chat…`;
  }
  const tab=document.querySelector('[data-studio="'+target+'"]');
  if(tab)tab.dataset.state=$("#presence").dataset.state;
  if(ready || value==="active")feed.working(!ready);
  controls();
}
function post(action,data,signal){
  return (action==="watch"?stream:fetch)("/controller/"+action,{method:"POST",mode:"same-origin",referrerPolicy:"same-origin",
    redirect:"error",cache:"no-store",signal,
    headers:{"X-Hub":"1","Content-Type":"application/json"},body:JSON.stringify({...data,target})});
}
async function* events(res){
  const reader=res.body.pipeThrough(new TextDecoderStream()).getReader();
  let pending="";
  try{
    while(true){
      const {done,value}=await reader.read();
      if(done)break;
      pending+=value;
      const lines=pending.split("\n");
      pending=lines.pop();
      for(const line of lines)yield JSON.parse(line);
    }
  }finally{reader.releaseLock();}
}
function disconnect(){
  clearTimeout(timer);
  clearTimeout(retry);
  observer?.abort();
  observer=null;
  decisionsForChat.reset();
}
async function watch(){
  if(!visible() || sending || observer || !ticket || stale)return;
  const active=observer=new AbortController();
  background=lazy && !panel.isConnected && !hydrated;
  let delay=500;
  try{
    const res=await post("watch",lazy?{ticket,mode:background?"background":"visible"}:{ticket},active.signal);
    if(!res.ok)throw new Error(say((await res.json()).error) || tr`Could not sync`);
    for await(const data of events(res)){
      if(active!==observer)return;
      if(data.error)throw new Error(say(data.error));
      decisionsForChat.update(data);
      if(data.state || data.syncedAt || data.contextStats)observeSession(target,data);
      if(data.state)state(data.state,data.activeTurn);
      if(data.notice)hint(data.notice);
      if(data.turns || data.background){
        if(data.turns){feed.page(data);hydrated=true;}
        if(data.background && panel.isConnected)loadLatest();
        welcomeText.textContent=agent?about||tr`Just type or speak.`:agentFor(target)==="Claude"?tr`Type or speak to give ${name} work.`:tr`Chats from the desktop app and the web both show up here.`;
        if(!data.standing){
          currentModel=data.model||"";
          currentEffort=data.effort||"";
          settings();
        }
      }
      current(data);
      if(data.turn)feed.live(data);
      if(data.catchup?.length && data.activeTurn){
        for(const message of data.catchup)feed.live({turn:data.activeTurn,message});
      }
      if((data.turn && !data.delta) || data.turns || data.catchup?.length)$("#latest").hidden=feed.nearEnd();
    }
  }catch(err){
    if(active!==observer)return;
    delay=5000;
    state(err.name==="Error" && err.message?err.message:tr`Sync dropped. Reconnecting…`);
  }finally{
    if(active===observer){
      observer=null;
      decisionsForChat.reset();
      retry=setTimeout(check,delay);
    }
  }
}
function check(){
  if(checking || sending || !visible() || stale)return;
  clearTimeout(timer);
  checking=true;
  if(!ticket)broken||=setTimeout(admit,PATIENCE);
  controls();
  checked=status();
}
async function status(){
  try{
    const res=await post("status",lazy && binding && Object.keys(models).length?{renew:true}:{},AbortSignal.timeout?.(15000)), data=await res.json();
    duty(data.duty);
    if(!res.ok){if(res.status===403)feed.clear();throw new Error(say(data.error)||tr`${name} is not connected`);}
    if(binding && binding!==data.binding){
      stale=true;
      images.forget();
      disconnect();
      voice.stop(true);
      feed.clear();
      throw new Error(tr`The connection of ${name} has changed. Tap “Retry” to load the page again. Your draft is kept.`);
    }
    binding=data.binding;
    if(boot && boot!==data.boot){
      // The Hub restarted. The conversation is the same, but its old file keys and cursors are gone.
      feed.clear();
      hydrated=false;
    }
    boot=data.boot;
    observeSession(target,data);
    identify();
    canSteer=data.canSteer===true;
    supportsImages=data.media===true;
    lazy=data.lazy===true;
    const chosen=model.value;
    if(!data.renewed)models=data.models;
    standing=data.standing===true;
    model.replaceChildren(...(standing?[]:[new Option(tr`Keep as is`,"")]),
      ...Object.entries(models).map(([id,m])=>new Option(m.label,id)));
    if(standing){currentModel=data.model;currentEffort=data.effort;waiting=data.waiting;settings();}
    else if(Object.hasOwn(models,chosen))model.value=chosen;
    else if(chosen)hint(tr`The model you chose is no longer available. Please check the current settings.`);
    if(!standing)updateLevels(effort.value);
    ticket=data.ticket;
    presence();
    state(data.state,data.activeTurn);
    watch();
  }catch(err){
    disconnect();
    // A recording goes on by itself and asks for a new ticket until the server is back.
    ticket="";
    state(err.name==="Error"?err.message:tr`Could not connect. Please try again later`);
  }finally{
    checking=false;
    controls();
    if(!stale && visible())timer=setTimeout(check,ticket?120000:3000);
  }
}
async function loadLatest(){
  if(!background || !ticket || stale || fetching || hydrated)return;
  fetching=true;
  try{
    const res=await post("history",{ticket,cursor:""});
    if(!res.ok)throw new Error();
    for await(const data of events(res)){
      if(data.error)throw new Error();
      if(data.turns && !stale){
        feed.page(data);
        hydrated=true;
      }
    }
  }catch{hint(tr`The history did not load. It will try again by itself.`,true);setTimeout(loadLatest,5000);}
  finally{fetching=false;}
}
earlier.onclick=async()=>{
  earlier.disabled=true;
  try{
    const res=await post("history",{ticket,cursor:earlier.dataset.cursor});
    if(!res.ok)throw new Error();
    for await(const data of events(res)){
      if(data.error)throw new Error();
      if(data.turns && !stale)feed.page(data,true);
    }
  }catch{hint(tr`Could not get earlier messages. Please tap again.`);}
  finally{earlier.disabled=false;}
};
log.onscroll=()=>{$("#latest").hidden=feed.nearEnd();};
$("#latest").onclick=feed.scroll;

// Every message has a number, kept until the page knows that it was accepted. The server stores a number once.
let number="";
async function* deliver(body){
  number||=crypto.randomUUID();
  for(const pause of [500,2000,0]){
    try{
      const res=await post("send",{...body,request:number});
      if(res.status===423&&pause){
        // Another writer held the database and nothing was stored. The number stays the same, so it cannot arrive twice.
        await new Promise(resolve=>setTimeout(resolve,pause));
        continue;
      }
      if(!res.ok){yield {error:say((await res.json()).error)||offline};return;}
      let heard=false;
      for await(const data of events(res)){
        if(data.accepted || data.already)number="";
        heard||=data.accepted||!!data.error;
        yield data;
      }
      if(heard)return;
    }catch(err){
      if(!number)return;
      if(!pause)throw err;
    }
    if(!pause)return;
    hint(tr`The connection dropped for a moment. Checking whether it arrived…`);
    await new Promise(resolve=>setTimeout(resolve,pause));
  }
}
async function submit(e){
  e.preventDefault();
  if(send.disabled)return;
  // Bind the click to the task the owner saw, even while finalizing speech.
  const expectedTurn=activeTurn;
  if(checking){
    queued=true;
    controls();
    hint(tr`Checking the connection, then sending…`);
    await checked;
    queued=false;
  }
  sending=true;
  controls();
  let posted=false;
  try{
    if(voice.current()){
      hint(tr`Finishing the last sentence…`);
      if(!await voice.stop())return;
    }
    if(!visible() || !ticket || stale || expectedTurn!==activeTurn || (!expectedTurn && !ready)){
      hint(tr`The task has changed, so the message was not sent. Please check the draft.`);
      return;
    }
    const own=text.value.trim();
    // A name may stay Chinese in what is English already. Only what came after that counts.
    if(prompts.wanted(spoken.reduce((rest,[,words])=>rest.replace(words,()=>""),own)) && text.value!==asSaid){
      hint(tr`Putting it into English…`);
      try{
        const words=await prompts.english(own,post,ticket);
        text.value=words;
        text.dispatchEvent(new Event("input"));
        turned(own,words);
      }catch(err){
        asSaid=text.value;  // The next click sends it as it is.
        hint(err.message&&err.name==="Error"?err.message:tr`It could not be put into English, so the Chinese stays. Click send again to send it as it is.`);
        return;
      }
      if(!visible() || !ticket || stale){hint(tr`The task has changed, so the message was not sent. Please check the draft.`);return;}
    }
    const said=spoken.filter(([,words,shown])=>shown&&text.value.includes(words)).map(([chinese])=>chinese).join("\n");
    const message=[text.value.trim(),...images.references()].filter(Boolean).join("\n");
    if(message.length>text.maxLength){hint(tr`Too long with the picture notes. Please shorten the draft.`);return;}
    if(!message && !images.has())return;
    if(message && !images.has() && onlyNames(message)){hint(tr`You have not said anything about it yet. Write or say something, then send.`);text.focus();return;}
    const attachments=images.values(),files=images.files();
    const override=customized && !expectedTurn;
    posted=true;
    hint(tr`Sending…`);
    // An already running older gateway streams replies directly on /send.
    // Negotiate the short acknowledgement only when advertised by the server.
    if(!canSteer)disconnect();
    let accepted=false, legacyTurn;
    for await(const data of deliver({text:message,ticket,said:said?said.slice(0,16000):undefined,images:attachments.length?attachments:undefined,files:files.length?files:undefined,expectedTurn:canSteer?expectedTurn:undefined,
      model:override?model.value:"",effort:override?effort.value:""})){
      if(data.error){hint(say(data.error));return;}
      if(data.accepted){
        accepted=true;
        text.value=asSaid="";
        spoken=[];
        text.dispatchEvent(new Event("input"));  // The field gets low again.
        images.accepted();
        customized=false;
        if(!canSteer){
          legacyTurn=data.turn;
          feed.accepted(legacyTurn,message);
        }
        if(!away())state("active",data.turn);
        hint(away()?tr`Saved. It arrives once the chat is back online.`:data.steered?tr`Added to the current task.`:tr`Sent. You can keep typing or speaking.`,true);
        feed.scroll();
      }else if(legacyTurn && data.item)feed.live({...data,turn:legacyTurn});
      else if(data.notice)hint(data.notice);
    }
    if(!accepted)hint(offline);
  }catch{hint(offline);}
  finally{
    sending=false;
    if(posted){
      ticket="";
      check();
    }
    controls();
  }
}
mic.onclick=()=>{
  if(voice.current()){voice.stop();return;}
  if(recording && recording!==target){
    hint(tr`${names[recording]} is recording. Please finish that first.`);
    return;
  }
  if(ticket && !sending && visible())voice.start();
};
$("#check").onclick=()=>{
  // Another conversation answers now. Only a fresh page may show it.
  if(stale)return document.querySelector("#refresh").click();
  disconnect();lazy=false;check();
};
model.onchange=()=>{if(standing)choose();else{customized=true;updateLevels();}};
effort.onchange=()=>{if(standing)choose();else customized=true;};
text.oninput=()=>{
  if(!voice.current() && !sending)hint("");
  if(!text.value)spoken=[];
  offer();
  controls();
};
text.onkeydown=e=>{
  if(e.key==="Enter" && (e.ctrlKey || e.metaKey) && !e.isComposing)submit(e);
};
$("form").onsubmit=submit;
for(const btn of panel.querySelectorAll(".suggestions button")){
  btn.onclick=()=>{if(!text.readOnly){text.setRangeText(btn.textContent,text.selectionStart,text.selectionEnd,"end");text.focus();controls();}};
}
function leave(){
  disconnect();
  voice.stop(true);
}
document.addEventListener("visibilitychange",()=>visible()?check():leave());
window.addEventListener("pagehide",()=>{leave();feed.clear();});
window.addEventListener("pageshow",e=>{if(e.persisted)check();});
return {panel,check,scroll:()=>{feed.scroll();loadLatest();}};
}

export function startChats(){
  for(const target of targets){
    const entry=makeChat(target);
    chats.set(target.id,entry);
    entry.check();
  }
}
// The newest note of a controller at work, if this page has read its conversation.
export const noteOf=target=>chats.get(target)?.panel.querySelector(".piece[data-state=busy] .piece-now")?.textContent||"";
export function chat(target="host"){
  const entry=chats.get(target);
  if(!entry)return document.createTextNode(tr`Unknown controller.`);
  requestAnimationFrame(()=>{paintSessions();entry.scroll();});
  return entry.panel;
}
