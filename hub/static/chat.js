import {syncClock} from "./clock.js";
import {english,say,tr} from "./lang.js";
import * as lane from "./lane.js";
import {api} from "./ui.js";
import {agentFor,linkFor,observeSession,paintSessions,standingIn} from "./rules.js";
import {timeline} from "./timeline.js";
import {dictation} from "./dictation.js";
import * as prompts from "./prompts.js";
import {attachment,preview,picker} from "./media.js";
import {showPictures,thumbs} from "./thumbs.js";
import {sender} from "./uploads.js";
import {decisions} from "./attention.js";
import {targets} from "./targets.js";
import {onlyNames} from "./floating.js";
import {chatDraft} from "./drafts.js";
import {stopButton} from "./stop.js";
import {dutyLine,writer} from "./shift.js";
const names=Object.fromEntries(targets.map(t=>[t.id,t.name]));
// A workspace that was opened while the page is on screen, see grow() in ultra.js. The other modules with a table of their own do the same.
document.addEventListener("joined",({detail:t})=>{names[t.id]=t.name;start(t);});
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
    <img src="/img/codex_idle.webp" loading="lazy" alt="" width="64" height="64">
    <div><h2></h2><small id="presence" role="status"></small></div>
    <button id="check" type="button" hidden>${tr`Retry`}</button>
  </div>
  <div class="dialogue" tabindex="0" role="log" aria-label="${tr`Controller chat`}">
    <button type="button" id="earlier" hidden>${tr`Load earlier messages ↑`}</button>
    <div class="welcome">
      <img src="/img/codex_wave.webp" loading="lazy" alt="" width="128" height="128">
      <h2></h2>
      <p>${tr`Loading the chat…`}</p>
      <div class="suggestions"><button>${tr`Check the server’s health`}</button><button>${tr`Show open to-dos`}</button></div>
    </div>
  </div>
  <button id="latest" type="button" hidden>${tr`Back to latest ↓`}</button>
  <p class="chat-away" role="status"></p>
  <div class="chat-tip"><small class="voice-time" hidden></small><small class="chat-info" role="status"></small><button type="button" class="chat-swap" hidden></button><small class="chat-wait" role="status"></small><button type="button" class="chat-back" hidden>${tr`Don’t send`}</button></div>
  <form class="composer">
    <div class="choices">
      <label>${tr`Model`}<select id="model"><option value="">${tr`Keep as is`}</option></select></label>
      <label>${tr`Reasoning effort`}<select id="effort"><option value="">${tr`Keep as is`}</option></select></label>
    </div>
    <div class="review-mode" hidden>
      <label>${tr`Picture size`} <select class="review-scale">
        <option value="512">${tr`Quick look`} · 512 px</option>
        <option value="1024">${tr`Closer look`} · 1024 px</option>
        <option value="2048">${tr`High resolution`} · 2048 px</option>
      </select></label>
      <small>${tr`For small print, measurements and final checks, send the original or a full-size crop.`}</small>
    </div>
    <div class="attachment-tray"></div>
    <div class="upload-errors use-spoken" aria-live="polite" aria-relevant="additions"></div>
    <textarea aria-label="${tr`Message the controller`}" maxlength="16000" rows="3" placeholder="${tr`Type, check it, then send…`}"></textarea>
    <div class="compose-actions">
      <button type="button" id="mic" aria-pressed="false" disabled title="${tr`Click to start speaking, click again to stop. Chinese and English both work, and speech is recognized on your own server.`}">
        <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" aria-hidden="true"><rect x="8.8" y="2.8" width="6.4" height="11.6" rx="3.2" fill="currentColor" fill-opacity=".17"/><path d="M5.3 11.2a6.7 6.7 0 0 0 13.4 0M12 17.9V21M9 21h6"/></svg>
        <span>${tr`Voice input`}</span>
      </button>
      <input type="file" multiple hidden>
      <button type="button" class="choose-image" title="${tr`Any format, up to 500 MB each. You can also drag files in or paste them`}" disabled>${tr`+ File`}</button>
      <label class="original" title="${tr`Keep the original file of this picture, with its camera data`}"><input type="checkbox">${tr`Original`}</label>
      <small>${tr`⌘ / Ctrl + Enter to send`}</small>
      <button type="button" class="stop" title="${tr`Stop the running answer. What is written already stays`}" aria-label="${tr`Stop`}" hidden></button>
      <button type="submit" class="primary" disabled>${tr`Send ↑`}</button>
    </div>
  </form>`;
const $ = selector => panel.querySelector(selector);
const text = $("textarea"), send = $("button[type=submit]"), mic = $("#mic");
$(".chat-head h2").textContent=name;
text.setAttribute("aria-label",tr`Message ${name}`);
text.placeholder=(tr`To ${name}`+" · "+tr`Type…`);
$("#presence").textContent=tr`Connecting to ${name}…`;
$(".welcome h2").textContent=tr`Chat with ${name}`;
$(".dialogue").setAttribute("aria-label",tr`Chat with ${name}`);
if(target!=="host"){
  $(".suggestions").remove();
  $(".welcome p").textContent=tr`Syncing ${name}…`;
}
const decisionsForChat=decisions(target,name,{post,ticket:()=>ticket,renew,about:target},value=>{
  const append=(text.value?"\n":"")+value;
  if(text.readOnly || voice.current() || text.value.length+append.length>text.maxLength)return false;
  text.value+=append;
  text.dispatchEvent(new Event("input"));
  location.hash=route;
  return true;
});
const log = $(".dialogue"), model = $("#model"), effort = $("#effort");
const levels = {none:tr`Close`,minimal:tr`Minimal`,low:tr`Low`,medium:tr`Medium`,high:tr`High`,xhigh:tr`Very high`,max:tr`Max`};
let hintTimer;
const hint = (msg,brief=false) => {
  clearTimeout(hintTimer);
  const info=$(".chat-info");
  if(info.textContent!==msg)info.textContent = msg;
  if(brief)hintTimer=setTimeout(()=>{if(info.textContent)info.textContent="";},5000);
};
// A session of the project itself may be away. Its messages wait, and the page says so.
const away=()=>ai&&!linkFor(target).there;
function presence(){
  if(!ai)return;
  const box=$(".chat-away"),{link}=linkFor(target);
  const text=!away()||!ticket?"":link==="offline"?tr`It is offline. What you send is kept and delivered once it is back.`:tr`It may be offline. What you send is kept and delivered once it is back.`;
  if(box.textContent!==text)box.textContent=text;
}
document.addEventListener("workstatus",presence);
const app=()=>agentFor(target)==="Claude"?tr`the Claude app`:tr`the Codex app`;
// Status arrives after this panel is built. Only the old Codex controller lacks a send log.
const offline=()=>knows()?tr`No reply, so it is unclear whether it arrived. Just send again. It will not arrive twice.`:tr`Could not confirm that it was sent. Please check in ${app()}, so it is not sent twice.`;
const earlier=$("#earlier"), small=thumbs(log,bring,(file,label)=>attachment(file,()=>openFile(file,[{file,label}]),label)), feed=timeline(log,earlier,openFile,by=>writer(by,name,duty.offered()),small,target);
// Another controller has other models and another state, so the page asks for all of it again.
const duty=dutyLine(target,$("form"),hint,()=>{models={};disconnect();check();},()=>feed.rename());
let stand=false;
function identify(){
  const before=panel.dataset.agent,was=stand;
  panel.dataset.agent=agentFor(target);
  stand=standingIn(target);
  if(before&&(before!==panel.dataset.agent||was!==stand))document.dispatchEvent(new CustomEvent("holder",{detail:target}));
}
identify();
const images=picker($("form"),panel,hint,controls,sender(target,()=>ticket,renew,()=>stale),name);
let supportsImages=false, lazy=false, hydrated=false, background=false, fetching=null, high=0, finalAt=0;
const unsettled=new Map();
function track(turnId,m){
  if(turnId!=="m"+m.id || !/^[1-9]\d*$/.test(m.id))return;
  const n=Number(m.id);
  if(n>high)high=n;
  if(m.role==="owner"){
    if(m.step==="seen"||m.step==="stopped")unsettled.delete(n);
    else if(m.step)unsettled.set(n,"owner");
  }else if(m.role==="agent"){
    if(m.final===true){
      if(n>finalAt)finalAt=n;
      unsettled.delete(n);
      for(const [id,role] of unsettled)if(role==="agent" && id<finalAt)unsettled.delete(id);
    }else if(m.final===false && n>finalAt)unsettled.set(n,"agent");
  }
}
function cursor(){
  let floor=high;
  for(const n of unsettled.keys())floor=Math.min(floor,n-1);
  return floor>0?String(floor):"";
}
function resetFeed(){fetching?.abort();fetching=null;feed.clear();hydrated=false;high=finalAt=0;unsettled.clear();}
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
const way={post,ticket:()=>ticket,renew,about:target};
let unsent=null;  // The stored draft, see the end of this function.
const own=prompts.tongue({text,swap:$(".chat-swap"),hint,changed:()=>unsent?.save(),...way});
const voice=dictation({text,mic,hint,controls,...way,turned:own.turned,wanted:own.wanted});
let gone=false,later=null;  // No network, or nobody at its other end. And the message that waits for it, see hold().
let models={}, ready=false, activeTurn="", sending=false, ticket="", binding, boot, timer, checking=false, checked=Promise.resolve(), queued=false, recheck=false;
// A Claude seat keeps one saved choice. The Codex app takes a choice per message instead.
let standing=false,waiting=false;
let canStop=false;
const stopping=stopButton($(".stop"),{post,hint,controls,check,take:()=>{const own=ticket;ticket="";return own;}});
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
  if(!sending && !text.value.trim() && !images.has())number="";
  unsent?.save();
  if(later && !sending && later.mark!==written())forgo();
  const busy=!!activeTurn;
  stopping(canStop?activeTurn:"",!!ticket&&!sending&&!stale,standing);
  images.update(supportsImages && !stale,sending);
  const draftReady=voice.current()?voice.listening():!!text.value.trim()||images.has();
  // A click during the short connection check counts: submit() waits for the result.
  send.disabled=images.undecided() || images.loading() || sending || queued || !draftReady || (!checking && !(gone && !stale) && (!ticket || (!ready && !busy)));
  const sendLabel=sending?tr`Sending…`:tr`Send ↑`;
  if(send.textContent!==sendLabel)send.textContent=sendLabel;
  send.title=busy?tr`Add to the task in progress`:tr`Send message`;
  model.disabled=sending || !ready && !standing || !Object.keys(models).length;
  effort.disabled=model.disabled || !model.value || effort.options.length<2;
  mic.disabled=sending || (!voice.current() && (queued || !ticket || stale));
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
  if(changed){
    settings();
    if(data.model && (!Object.hasOwn(models,data.model) || data.effort && !(models[data.model]?.levels||[]).includes(data.effort)))check();
  }
  return true;
}
async function choose(){
  const picked=[model.value,effort.value||currentEffort];
  model.disabled=effort.disabled=true;
  try{
    const saved=await api("engine","POST",{space:target,model:picked[0],effort:picked[1],seen:currentModel+"/"+currentEffort});
    current({...saved,standing:true});
    settings();
    hint(tr`Changed to ${models[saved.model].label}`+" · "+tr`${levels[saved.effort]}.${saved.waiting?tr` It switches once the current work is done, and the chat is kept.`:""}`);
  }catch(err){hint(err.message);settings();if(err.status===409)check();}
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
  const here=$("#presence"),sayState=ready?linkFor(target)?.text||(tr`Connected`+" · "+tr`in sync with the app`):activeTurn?tr`Busy. You can add something any time`:value==="active"?tr`Checking the task. You can start a draft`:value;
  if(here.textContent!==sayState)here.textContent=sayState;
  here.dataset.state=offline?"offline":ready?"ready":"busy";
  line(offline);
  if(!welcome.hidden){
    const title=offline?tr`Could not connect to ${name}`:tr`Chat with ${name}`;
    const body=offline?value+(stale?"":(english?" ":"")+tr`It reconnects by itself.`):tr`Loading the chat…`;
    if(welcomeTitle.textContent!==title)welcomeTitle.textContent=title;
    if(welcomeText.textContent!==body)welcomeText.textContent=body;
  }
  const tab=document.querySelector('[data-studio="'+target+'"]');
  if(tab)tab.dataset.state=here.dataset.state;
  feed.working(value==="active");
  controls();
  resume();
}
function post(action,data,signal){
  return (action==="watch"?lane.stream:fetch)("/controller/"+action,{method:"POST",mode:"same-origin",referrerPolicy:"same-origin",
    redirect:"error",cache:"no-store",signal,...(action==="watch"&&{near:()=>panel.isConnected}),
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
  fetching?.abort();
  fetching=null;
  decisionsForChat.reset();
}
function showLatest(data){
  unsettled.clear();
  for(const t of data.turns)for(const m of t.messages)track(t.id,m);
  feed.page(data);
  hydrated=true;
}
async function watch(){
  if(!visible() || observer || !ticket || stale)return;
  if(sending){recheck=true;return;}
  const active=observer=new AbortController();
  background=lazy && !panel.isConnected && !hydrated;
  if(!background){fetching?.abort();fetching=null;}
  let delay=500,quiet=true;
  // Some proxies hold a stream until it ends. A finite history page can still get through.
  const blocked=lazy && !background && setTimeout(async()=>{
    if(active!==observer || !panel.isConnected || !ticket)return;
    $("#presence").textContent=tr`Sync dropped. Reconnecting…`;
    $("#presence").dataset.state="offline";
    admit();
    try{
      const page=await post("history",{ticket,cursor:""},active.signal);
      if(page.ok)for await(const data of events(page)){
        if(!quiet || active!==observer)return;
        if(data.turns)showLatest(data);
      }
    }catch{/* The watch has its own timeout and retry. */}
  },15000);
  try{
    const since=!background && hydrated && !feed.crowded?cursor():"";
    const res=await post("watch",lazy?{ticket,mode:background?"background":"visible",...(since?{since}:{})}:{ticket},active.signal);
    if(!res.ok)throw new Error(say((await res.json()).error) || tr`Could not sync`);
    for await(const data of events(res)){
      if(active!==observer)return;
      if(quiet){quiet=false;clearTimeout(blocked);}
      if(data.error)throw new Error(say(data.error));
      decisionsForChat.update(data);
      if(data.state || data.syncedAt || data.contextStats || data.duty)observeSession(target,data);
      if(data.duty||data.agent)identify();
      if("newSince" in data)feed.began(data.newSince);
      if(!ai && "sessionReady" in data){
        const box=$(".chat-away"),ready=data.sessionReady||"";
        if(box.dataset.ready!==ready){
          box.dataset.ready=ready;
          box.replaceChildren();
          if(ready){
            const start=document.createElement("button");
            start.type="button";start.className="say-this";
            start.textContent=tr`Start the new session`;
            start.onclick=async()=>{
              start.disabled=true;
              try{
                const res=await post("new-session",{ready});
                if(!res.ok)throw new Error(say((await res.json()).error));
                if(box.dataset.ready===ready)box.replaceChildren();
              }catch(error){hint(error.message);start.disabled=false;}
            };
            box.append(tr`Ready for a new session`+" ",start);
          }
        }
      }
      if("canStop" in data)canStop=data.canStop;
      if(data.state)state(data.state,data.activeTurn);
      if(data.notice)hint(say(data.notice));
      if(data.turns || data.background){
        if(data.turns)showLatest(data);
        if(data.background && panel.isConnected)loadLatest();
        welcomeText.textContent=agent?about||tr`Just type.`:agentFor(target)==="Claude"?tr`Send ${name} a task.`:tr`Chats from the desktop app and the web both show up here.`;
        if(!data.standing){
          currentModel=data.model||"";
          currentEffort=data.effort||"";
          settings();
        }
      }
      current(data);
      if(data.turn){
        if(data.message)track(data.turn,data.message);
        feed.live(data);
      }
      if(data.catchup?.length && data.activeTurn){
        feed.live({turn:data.activeTurn,messages:data.catchup});
      }
      if((data.turn && !data.delta) || data.turns || data.catchup?.length)$("#latest").hidden=feed.nearEnd();
    }
  }catch(err){
    if(active!==observer)return;
    delay=5000;
    state(err.name==="Error" && err.message?err.message:tr`Sync dropped. Reconnecting…`);
  }finally{
    clearTimeout(blocked);
    active.abort();  // A local error can end this loop while the lane keeps sending.
    if(active===observer){
      observer=null;
      decisionsForChat.reset();
      retry=setTimeout(check,delay);
    }
  }
}
let backoff=0;
function check(){
  if(checking || !visible() && !voice.current() || stale)return;
  if(sending){recheck=true;return;}
  recheck=false;
  clearTimeout(timer);
  checking=true;
  if(!ticket)broken||=setTimeout(admit,PATIENCE);
  else if(!observer && hydrated){
    // After sleep the old words stay in view while we check the connection.
    $("#presence").textContent=tr`Connecting to ${name}…`;
    $("#presence").dataset.state="offline";
    head.hidden=false;
  }
  controls();
  checked=status();
}
function replaced(){
  forgo();  // A new session needs a fresh send. Keep the draft and let the page reload.
  stale=true;
  ticket="";
  gone=false;
  images.forget();
  disconnect();
  voice.stop(true);
  resetFeed();
  document.dispatchEvent(new CustomEvent("replaced",{detail:target}));
  return tr`The connection of ${name} has changed. Click “Retry” to reload the page and your saved drafts.`;
}
// A new ticket for the same conversation. While a message is on its way or the page is hidden, check() waits and only the ticket is asked for.
async function renew(){
  if(stale)return;
  if(!sending && (visible() || voice.current())){check();return checked;}
  try{
    const res=await post("status",{renew:true},AbortSignal.timeout?.(15000)),data=await res.json();
    if(stale)return;
    if(res.ok && data.binding===binding)ticket=data.ticket;
    else if(res.ok && binding && data.binding && data.binding!==binding)state(replaced());
  }catch{/* The next try asks again. */}
}
async function status(){
  let release,refused=false;
  try{
    const started=Date.now(),request=post("status",lazy && binding && Object.keys(models).length?{renew:true}:{},AbortSignal.timeout?.(15000));
    if(!observer && !backoff && visible())release=lane.prepare?.();
    const res=await request;
    syncClock(res,started);
    if(stale)return;
    refused=res.status===401 || res.status===403;
    if(refused){forgo();disconnect();resetFeed();}
    const data=await res.json();
    if(stale)return;
    duty(data.duty);
    if(!res.ok){
      if(data.duty){observeSession(target,{...(data.duty.offered&&data.duty.name?{agent:data.duty.name}:{}),duty:data.duty});identify();}
      throw new Error(say(data.error)||tr`${name} is not connected`);
    }
    if(binding && binding!==data.binding)throw new Error(replaced());
    binding=data.binding;
    if(boot && boot!==data.boot){
      // The Hub restarted. The conversation is the same, but its old file keys and cursors are gone.
      disconnect();
      resetFeed();
    }
    boot=data.boot;
    observeSession(target,data);
    identify();
    canSteer=data.canSteer===true;
    canStop=data.canStop===true;
    supportsImages=data.media===true;
    lazy=data.lazy===true;
    const chosen=model.value;
    if(!data.renewed || Object.keys(data.models||{}).length)models=data.models;
    standing=data.standing===true;
    model.replaceChildren(...(standing?[]:[new Option(tr`Keep as is`,"")]),
      ...Object.entries(models).map(([id,m])=>new Option(m.label,id)));
    if(standing){currentModel=data.model;currentEffort=data.effort;waiting=data.waiting;settings();}
    else if(Object.hasOwn(models,chosen))model.value=chosen;
    else if(chosen)hint(tr`The model you chose is no longer available. Please check the current settings.`);
    if(!standing)updateLevels(effort.value);
    ticket=data.ticket;
    backoff=0;
    gone=false;
    presence();
    state(data.state,data.activeTurn);
    watch();
  }catch(err){
    disconnect();
    // A recording goes on by itself and asks for a new ticket until the server is back.
    ticket="";
    gone=!refused && err.name!=="Error";
    backoff=refused?60000:gone?Math.min(30000,backoff*2||3000):3000;
    state(err.name==="Error"?err.message:tr`Could not connect. Please try again later`);
  }finally{
    release?.();
    checking=false;
    controls();
    resume();
    if(!stale && visible())timer=setTimeout(check,ticket?120000:backoff||3000);
  }
}
const HISTORY_WAIT=30000;
async function loadLatest(){
  if(!background || !ticket || stale || fetching || hydrated)return;
  const active=fetching=new AbortController(),limit=setTimeout(()=>active.abort(),HISTORY_WAIT);
  try{
    const res=await post("history",{ticket,cursor:""},active.signal);
    if(active!==fetching)return;
    if(!res.ok)throw new Error();
    for await(const data of events(res)){
      if(active!==fetching)return;
      if(data.error)throw new Error();
      if(data.turns && !stale && background && !hydrated)showLatest(data);
    }
    if(!hydrated)throw new Error();  // The stream can end before the first page.
  }catch{
    if(active!==fetching)return;
    hint(tr`The history did not load. It will try again by itself.`,true);
    setTimeout(()=>{if(visible()&&panel.isConnected)loadLatest();},5000);
  }finally{clearTimeout(limit);if(active===fetching)fetching=null;}
  if(hydrated && background && !stale && (high || standing || ai)){
    background=false;
    if(observer){const old=observer;observer=null;old.abort();}
    watch();
  }
}
earlier.onclick=async()=>{
  earlier.disabled=true;
  const cursor=earlier.dataset.cursor;
  try{
    const res=await post("history",{ticket,cursor},AbortSignal.timeout?.(HISTORY_WAIT));
    if(cursor!==earlier.dataset.cursor)return;
    // The Hub has restarted, for example. The same button would never work again, and the answer says what does.
    if(res.status===409)return hint(say((await res.json()).error));
    if(!res.ok)throw new Error();
    for await(const data of events(res)){
      if(data.error)throw new Error();
      if(data.turns && !stale && cursor===earlier.dataset.cursor)feed.page(data,true);
    }
  }catch{hint(tr`Could not get earlier messages. Please click again.`);}
  finally{earlier.disabled=false;}
};
let atEnd=true;
log.onscroll=()=>{$("#latest").hidden=atEnd=feed.nearEnd();};
// The keyboard of a phone takes the lower half. Whoever reads the end keeps seeing it.
new ResizeObserver(()=>{if(atEnd)feed.scroll();}).observe(log);
$("#latest").onclick=feed.scroll;

// Every message has a number, kept until the page knows that it was accepted. The server stores a number once.
let number="";
// A bad network keeps silent instead of failing. Pictures travel inside the message, so a large one gets more time.
const SILENT=20000,SLOWEST=8;  // Milliseconds, and characters in one of them.
async function* deliver(body){
  number||=crypto.randomUUID();
  unsent.save();  // Also over a reload the same message keeps it.
  const size=JSON.stringify(body).length;
  let tried=false;
  for(const pause of [500,2000,0]){
    const hung=new AbortController(),limit=SILENT+size/SLOWEST;
    let clock=setTimeout(()=>hung.abort(),limit);
    try{
      const res=await post("send",{...body,request:number},hung.signal);
      if(res.status===423&&pause){
        // Another writer held the database and nothing was stored. The number stays the same, so it cannot arrive twice.
        await new Promise(resolve=>setTimeout(resolve,pause));
        continue;
      }
      // The ticket was used by the try before, whose answer did not come.
      if(res.status===409&&tried){yield {uncertain:true};return;}
      if(res.status===401||res.status===403){
        // A refusal can have an empty or interrupted body. Never retry it.
        yield {error:(await res.json().catch(()=>null))?.error||tr`Not confirmed as sent`};
        return;
      }
      if(!res.ok){
        const error=say((await res.json()).error);
        yield error?{error}:{uncertain:true};
        return;
      }
      let heard=false;
      for await(const data of events(res)){
        clearTimeout(clock);
        // A restart can cut the stream after a heartbeat or even after acceptance, before EOF.
        if(data.accepted || data.already)number="";
        if(number || canSteer)clock=setTimeout(()=>hung.abort(),limit);
        heard||=data.accepted||!!data.error;
        yield data;
      }
      if(heard)return;
    }catch(err){
      if(!number)return;
      if(!pause)throw err;
    }finally{clearTimeout(clock);}
    tried=true;
    if(!pause)return;
    hint(tr`The connection dropped for a moment. Checking whether it arrived…`);
    await new Promise(resolve=>setTimeout(resolve,pause));
  }
}
// A message that did not get out waits here for the network, as long as the page is open and nobody changes it. It then goes the usual
// way with the number it has, so it cannot arrive twice. `tries`: how often it went out by itself. `sent`: an earlier try may have arrived.
const TRIES=3;
const written=(speaking=false)=>JSON.stringify([speaking?null:prompts.unturned(text.value,own.kept.pairs),images.list().map(f=>f.name+"/"+f.size).sort(),images.look()]);
// The seat keeps its log when Codex stands in for Claude.
const knows=()=>standing||!!ai||agentFor(target)==="Claude";
function forgo(){
  later=null;
  $(".chat-wait").textContent="";
  $(".chat-back").hidden=true;
}
$(".chat-back").onclick=()=>{
  const {sent}=later;
  forgo();
  hint(sent?offline():tr`Not sent. It is still in the field.`);
};
function resume(){
  if(!later || sending || checking || gone || !ticket || !visible() || voice.current() || send.disabled)return;
  const {tries,sent,expectedTurn}=later;
  // Codex would take it into the task that runs now, or twice. A seat puts it into its log in order, and only once.
  if(!knows() && (sent || expectedTurn!==activeTurn)){
    forgo();
    hint(sent?offline():tr`The task has changed, so the message was not sent. Please check the draft.`);
    return;
  }
  submit(null,tries+1);
}
async function submit(e,tries=0){
  e?.preventDefault();
  if(send.disabled)return;
  forgo();
  // Bind the click to the task the owner saw, even while finalizing speech.
  const expectedTurn=activeTurn;
  function hold(tries,sent=false){
    // A drop while sending waits in the picker. A retry must never take it along.
    if(sending && images.pending()){hint(sent?offline():tr`Not sent. It is still in the field.`);return;}
    if(tries>=TRIES || sent && !knows()){hint(sent?offline():tr`Not connected, so this has not been sent. Press “Send ↑” again once it is back.`);return;}
    later={mark:written(),tries,sent,expectedTurn};
    hint("");
    $(".chat-wait").textContent=sent?tr`No reply, so it is unclear whether it arrived. It tries again by itself once you are back online, and never arrives twice.`:tr`No network, so this has not been sent. It goes out by itself once you are back online.`;
    $(".chat-back").hidden=false;
  }
  if(gone && !stale && !voice.current()){hold(0);check();return;}
  // The files of a stored draft may still be on their way into the tray. The message never leaves without them.
  if(checking || images.pending()){
    const speaking=voice.current(),draft=written(speaking);
    // Restored placeholders can become files. A file already picked must stay the same object.
    const picked=images.list().filter(f=>f instanceof File);
    queued=true;
    controls();
    hint(tr`Checking the connection, then sending…`);
    await checked;
    const refused=ticket && !stale && await images.settled();
    queued=false;
    const replaced=picked.some(file=>!images.list().includes(file));
    if(!refused && (replaced || speaking!==voice.current() || draft!==written(speaking))){
      hint(tr`Not sent. It is still in the field.`);
      controls();
      return;
    }
    if(refused || images.undecided()){controls();return;}  // The picker has said why.
  }
  const complete=()=>{
    if(images.whole())return true;
    hint(tr`An attachment is not ready, so this was not sent. Look at the attachments, add them again or remove them, then send.`);
    return false;
  };
  if(ticket && !stale && !complete()){controls();return;}
  sending=true;
  controls();
  let posted=false;
  try{
    if(voice.current()){
      hint(tr`Finishing the last sentence…`);
      if(!await voice.stop())return;
    }
    if(!ticket&&!stale&&gone){hold(tries);return;}
    if(!ticket&&!stale){hint(tr`Not connected, so this has not been sent. Press “Send ↑” again once it is back.`);return;}
    const changed=()=>!visible() || !ticket || stale || expectedTurn!==activeTurn || (!expectedTurn && !ready);
    if(changed()){
      hint(tr`The task has changed, so the message was not sent. Please check the draft.`);
      return;
    }
    const whole=()=>[own.words().trim(),...images.references()].filter(Boolean).join("\n");
    // Before the translation, which may write such a line in another way.
    if(whole() && !images.has() && onlyNames(whole())){
      hint(tr`Write a message first.`);
      if(document.activeElement===send || document.activeElement===document.body)text.focus();
      return;
    }
    try{await own.ready();}catch(err){if(err.away)hold(tries);else hint(err.message);return;}
    if(tries && !visible()){hold(tries-1);return;}
    if(changed()){hint(tr`The task has changed, so the message was not sent. Please check the draft.`);return;}
    const said=own.said(),message=whole();
    if(message.length>text.maxLength){hint(tr`Too long with the picture notes. Please shorten the draft.`);return;}
    if(!message && !images.has())return;
    if(!complete())return;  // Added while the words were turned into English.
    const attachments=images.values(),files=images.files();
    const override=customized && !expectedTurn;
    posted=true;
    hint(tr`Sending…`);
    // An already running older gateway streams replies directly on /send.
    // Negotiate the short acknowledgement only when advertised by the server.
    if(!canSteer)disconnect();
    let accepted=false, legacyTurn;
    for await(const data of deliver({text:message,ticket,said,images:attachments.length?attachments:undefined,files:files.length?files:undefined,expectedTurn:canSteer?expectedTurn:undefined,
      model:override?model.value:"",effort:override?effort.value:""})){
      if(data.uncertain){hold(tries,true);return;}
      // The first version took the file IDs. Keep the files for the owner's next click.
      if(data.already&&files.length){ticket="";images.reupload();}
      if(data.error){hint(say(data.error));return;}
      if(data.accepted){
        accepted=true;
        text.value="";
        text.dispatchEvent(new Event("input"));  // The field gets low again.
        images.accepted();
        unsent.sent();
        customized=false;
        if(!canSteer){
          legacyTurn=data.turn;
          feed.accepted(legacyTurn,message);
        }
        if(!away())state("active",data.turn);
        hint(away()?tr`Saved. It arrives once the chat is back online.`:data.steered?tr`Added to the current task.`:tr`Sent. You can keep typing.`,true);
        feed.scroll();
      }else if(legacyTurn && data.item)feed.live({...data,turn:legacyTurn});
      else if(data.notice)hint(say(data.notice));
    }
    if(!accepted)hold(tries,true);
  }catch{hold(tries,true);}
  finally{
    sending=false;
    if(posted || later)ticket="";
    if(posted || later || recheck){
      recheck=false;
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
  controls();
};
text.onkeydown=e=>{
  if(e.key==="Enter" && (e.ctrlKey || e.metaKey) && !e.isComposing)submit(e);
};
$("form").onsubmit=e=>submit(e);
for(const btn of panel.querySelectorAll(".suggestions button")){
  btn.onclick=()=>{if(!text.readOnly){text.setRangeText(btn.textContent,text.selectionStart,text.selectionEnd,"end");text.focus();controls();}};
}
// In the background nobody is listening any more, but what was said is still written down. Only leaving the page ends that.
document.addEventListener("visibilitychange",()=>{if(visible())check();else{disconnect();voice.stop();}});
window.addEventListener("pagehide",()=>{disconnect();voice.stop(true);resetFeed();});
// A phone knows at once that it has no network, and that it is out of the tunnel. A message on its way finds out by itself.
window.addEventListener("offline",()=>{
  if(sending||stale)return;
  disconnect();
  ticket="";
  gone=true;
  state(tr`No network. The page connects by itself once there is one.`);
  clearTimeout(broken);
  admit();
  timer=setTimeout(check,3000);
});
window.addEventListener("online",()=>{backoff=0;clearTimeout(retry);check();});
window.addEventListener("pageshow",e=>{if(e.persisted)check();});
unsent=chatDraft("chat/"+target,text,{images,number:{get:()=>number,set:value=>{number=value;}}});
const blocksReload=allowSaved=>images.has()&&(!allowSaved||!images.canReload()||!unsent.filesKept());
return {panel,check,blocksReload,scroll:()=>{feed.scroll();loadLatest();}};
}

function start(target){
  const entry=makeChat(target);
  chats.set(target.id,entry);
  entry.check();
}
export function startChats(){targets.forEach(start);}
// The newest note of a controller at work, if this page has read its conversation.
export const noteOf=target=>chats.get(target)?.panel.querySelector(".piece[data-state=busy] .piece-now")?.textContent||"";
// The same without touching what the owner looks at.
export const panelOf=target=>chats.get(target)?.panel;
export const attachmentsBlock=allowSaved=>[...chats.values()].some(c=>c.blocksReload(allowSaved));
export function chat(target="host"){
  const entry=chats.get(target);
  if(!entry)return document.createTextNode(tr`Unknown controller.`);
  requestAnimationFrame(()=>{paintSessions();entry.scroll();});
  return entry.panel;
}
