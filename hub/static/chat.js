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
// A delivery warning stays visible even while typing or reading an older answer.
const delays={
  working:tr`Received. The controller is working. Check progress and wait for this turn to finish.`,
  unanswered:tr`Received. No reply or current activity signal. Check the controller session.`,
  draft:tr`Draft in controller input. Message saved. Check the controller window. Do not resend.`,
  cover:tr`Controller input covered. Message saved. Close the overlay. Do not resend.`,
  question:tr`Question covering controller input. Message saved. Check the question. Do not resend.`,
  paste:tr`Pasted message not visible yet. Message saved. Check the controller window. Do not resend.`,
  disk:tr`The server has no space for the picture. Check the disk. Do not resend.`,
  compact:tr`Controller compacting context. Message saved. Wait for it to finish. Do not resend.`,
  turn:tr`A turn is running. Wait for it to end and check for a receipt. Do not resend.`,
  handover:tr`Handover incomplete. Message saved. Check handover progress. Do not resend.`,
  stopping:tr`Stop unconfirmed. Message saved. Wait for the turn to end. Do not resend.`,
  offline:tr`Message saved. No current controller heartbeat. Check that the controller is running. Do not resend.`,
  queue:tr`Message saved. The controller has not picked it up. Check the queue. Do not resend.`,
  receipt:tr`Message handed off. Receipt unconfirmed. Wait for the automatic check. Do not resend.`,
  refused:tr`Controller did not take the message. Message saved. Wait for the automatic retry in a few minutes. Do not resend.`,
  missing:tr`The controller's program is not on this server. The message is saved. You can switch the controller. Do not send it again.`,
  login:tr`Sign-in expired. Message saved. Check your account sign-in. Do not resend.`,
  quota:tr`Quota used up. Message saved. Wait for automatic delivery when quota resets.`,
};
const names=Object.fromEntries(targets.map(t=>[t.id,t.name]));
// A workspace that was opened while the page is on screen, see grow() in ultra.js. The other modules with a table of their own do the same.
document.addEventListener("joined",({detail:t})=>{names[t.id]=t.name;start(t);});
document.addEventListener("left",({detail:id})=>{chats.get(id)?.leave();chats.delete(id);});
const chats=new Map(), bar=document.querySelector("#recording");
// Also the same value written again makes the browser style the page anew, for every letter and every sign of life of every chat.
const put=(el,values)=>{for(const key in values)if(el[key]!==values[key])el[key]=values[key];};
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
    <div><small id="presence" role="status"></small></div>
    <button id="check" type="button" hidden>${tr`Retry`}</button>
  </div>
  <p class="nobody" role="status"></p>
  <div class="dialogue" tabindex="0" role="log">
    <button type="button" id="earlier" hidden>${tr`Earlier messages ↑`}</button>
    <div class="welcome">
      <h2></h2>
      <p>${tr`Loading the chat…`}</p>
      ${target==="host"?`<details><summary>${tr`Examples`}</summary><div class="suggestions"><button>${tr`Check the server’s health`}</button><button>${tr`Show open to-dos`}</button></div></details>`:""}
    </div>
  </div>
  <button id="latest" type="button" hidden>${tr`Back to latest ↓`}</button>
  <p class="chat-away" role="status"></p>
  <div class="bridge-change" role="status"></div>
  <div class="chat-tip"><div class="live-effort" hidden><button type="button" class="quick-model" hidden></button><label>${tr`Reasoning effort`} <select aria-label="${tr`Reasoning effort`}"></select></label><small role="status" hidden></small></div><small class="voice-time" hidden></small><small class="delivery-wait" role="status"></small><small class="send-wait" role="status"></small><small class="chat-info" role="status"></small><small class="draft-risk" role="status"></small><button type="button" class="chat-swap" hidden></button><small class="chat-wait" role="status"></small><button type="button" class="chat-back" hidden>${tr`Don’t send`}</button></div>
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
    <textarea maxlength="16000" rows="1" placeholder="${tr`Send a message…`}"></textarea>
    <div class="compose-actions">
      <button type="button" id="mic" aria-pressed="false" disabled title="${tr`Click to start speaking, click again to stop. Chinese and English both work, and speech is recognized on your own server.`}">
        <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" aria-hidden="true"><rect x="8.8" y="2.8" width="6.4" height="11.6" rx="3.2" fill="currentColor" fill-opacity=".17"/><path d="M5.3 11.2a6.7 6.7 0 0 0 13.4 0M12 17.9V21M9 21h6"/></svg>
        <span>${tr`Voice input`}</span>
      </button>
      <input type="file" multiple hidden>
      <button type="button" class="choose-image" title="${tr`Any format, up to 500 MB each. You can also drag files in or paste them`}" disabled>${tr`+ File`}</button>
      <label class="original" title="${tr`Keep the original file of this picture, with its camera data`}"><input type="checkbox">${tr`Original`}</label>
      <button type="button" class="stop" title="${tr`Stop the running answer. What is written already stays`}" aria-label="${tr`Stop`}" hidden></button>
      <button type="submit" class="primary" disabled>${tr`Send ↑`}</button>
    </div>
  </form>`;
const $ = selector => panel.querySelector(selector);
const text = $("textarea"), send = $("button[type=submit]"), mic = $("#mic");
text.setAttribute("aria-label",tr`Message ${name}`);
$("#presence").textContent=tr`Connecting to ${name}…`;
$(".welcome h2").textContent=tr`Chat with ${name}`;
$(".dialogue").setAttribute("aria-label",tr`Chat with ${name}`);
if(target!=="host"){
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
const log = $(".dialogue"), latest = $("#latest"), model = $("#model"), effort = $("#effort");
const levels = {none:"Off",minimal:"Minimal",low:"Low",medium:"Medium",high:"High",xhigh:"Very high",max:"Max",ultra:"Ultra",persistent:"Persistent"};
const liveEffort=$(".live-effort"),quickEffort=liveEffort.querySelector("select"),soon=liveEffort.querySelector("small"),again=$("#check");
const choicesBox=$(".choices"),quickModel=liveEffort.querySelector(".quick-model");
quickModel.onclick=()=>$(".receiver")?.click();
let savingEffort=false;
quickEffort.onchange=()=>{effort.value=quickEffort.value;choose();};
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
  const text=!away()||!ticket?"":link==="offline"?tr`Controller offline. Messages will be saved. Wait for automatic delivery on reconnect.`:tr`Connection unknown. Messages will be saved. Wait for automatic delivery on reconnect.`;
  if(box.textContent!==text)box.textContent=text;
}
document.addEventListener("workstatus",presence);
// A project-run agent keeps the same inbox across handovers. A separate element
// lets the ordinary connection warning, composer and unsent draft stay intact.
let changeView="",changing=false;
function showHandover(data){
  if(!ai||!data||changing)return;
  const key=JSON.stringify(data);
  if(changeView===key)return;
  changeView=key;
  const box=$(".bridge-change"),{phase,blocked,version}=data;
  const waiting=["preparing","ready","confirmed"].includes(phase);
  const outdated=blocked==="changed";
  const messages={
    preparing:tr`The project controller was asked to prepare a handover. Switching still needs your confirmation.`,
    ready:tr`Handover ready. Waiting for your confirmation.`,
    confirmed:tr`Confirmed. Waiting for the project controller to begin.`,
    starting:tr`Handover in progress. Messages are saved for delivery after the switch.`,
    done:tr`The project confirmed that the new session has taken over.`,
    failed:tr`Handover incomplete. Duty unconfirmed. Check the current controller.`,
    cancelled:tr`Handover cancelled.`
  };
  const reason={busy:tr`Still working. No switch made. Wait until idle to switch.`,pending:tr`Messages pending. No switch made. Wait for them to finish.`,
    offline:tr`Session offline. No switch made. Wait for reconnection.`,unknown:tr`Session status unknown. No switch made. Wait for project confirmation.`,
    changed:tr`New message arrived. No switch made. Prepare the handover again.`};
  box.replaceChildren();
  const button=(op,label)=>{
    const b=document.createElement("button");
    b.type="button";b.dataset.change=op;b.className="say-this";b.textContent=label;
    b.onclick=async()=>{
      if(changing||changeView!==key)return;
      if(op==="prepare"&&!confirm(tr`Ask the project controller to prepare a handover for ${name}? This session will continue until you confirm the switch.`))return;
      if(op==="confirm"&&!confirm(tr`Start a new session for ${name}? Chat history stays here. The new session will continue from the handover.`))return;
      changing=true;
      for(const el of box.querySelectorAll("button"))el.disabled=true;
      try{
        const res=await post("bridge-change",{op,version},AbortSignal.timeout?.(15000));
        if(!res.ok)throw Error();
        const next=await res.json();
        changing=false;showHandover(next);
      }catch{
        changeView="";hint(tr`Handover unconfirmed. Check the latest handover status.`);
      }finally{
        changing=false;
        if(b.isConnected)for(const el of box.querySelectorAll("button"))el.disabled=false;
      }
    };
    box.append(b);
  };
  if(messages[phase]){
    const status=document.createElement("span");
    status.textContent=[messages[phase],data.summary,waiting&&reason[blocked]].filter(Boolean).join(" ");
    box.append(status);
  }
  if(!waiting&&phase!=="starting"||outdated)button("prepare",outdated?tr`Prepare again`:tr`Hand over to a new session`);
  if(phase==="ready"&&!blocked)button("confirm",tr`Start the new session`);
  if(waiting)button("cancel",tr`Cancel handover`);
}

// Status arrives after this panel is built. Only the old Codex controller lacks a send log.
const offline=()=>knows()?tr`No reply, so it is unclear whether it arrived. Just send again. It will not arrive twice.`:tr`Delivery unconfirmed. Check in the Codex app. Do not resend.`;
const earlier=$("#earlier"), small=thumbs(log,bring,(file,label)=>attachment(file,()=>openFile(file,[{file,label}]),label)), feed=timeline(log,earlier,openFile,by=>writer(by,name,duty.offered()),small,target);
// Another controller has other models and another state, so the page asks for all of it again.
const duty=dutyLine(target,$("form"),hint,()=>{models={};disconnect();check();},()=>feed.rename());
let stand=false;
function identify(){
  const before=panel.dataset.agent,was=stand;
  const now=agentFor(target);
  if(panel.dataset.agent!==now)panel.dataset.agent=now;
  stand=standingIn(target);
  if(before&&(before!==panel.dataset.agent||was!==stand))document.dispatchEvent(new CustomEvent("holder",{detail:target}));
}
identify();
const images=picker($("form"),panel,hint,controls,sender(target,()=>ticket,renew,()=>stale),name);
let came;
const arrived=new Promise(done=>{came=done;});  // The first page of this chat is there, or it has no connection.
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
function resetFeed(){
  fetching?.abort();fetching=null;feed.clear();hydrated=false;high=finalAt=0;unsettled.clear();
  if(panel.dataset.find){delete panel.dataset.find;panel.dispatchEvent(new Event("historyreset"));}
}
async function bring(file,signal,small){
  return ticket && !stale?post("asset",{ticket,key:file.key,...(small?{small}:{})},signal):null;
}
async function openFile(file,pictures){
  if(!ticket || stale){hint(tr`Not connected. Action skipped. Connect to the controller first.`);return;}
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
    document.body.classList.add("recording");
    bar.querySelector("a").href=route;
    bar.querySelector("button").onclick=()=>voice.stop();
  }else if(recording===target){
    clearInterval(elapsedTimer);
    $(".voice-time").hidden=true;
    bar.hidden=true;
    document.body.classList.remove("recording");
    recording=null;
  }
}

// Keep one clock through connection checks, preparation and receipt. A heartbeat is no receipt.
let waitClock,slow=false,posted=false,restored=false;
function sendWait(){
  const box=$(".send-wait"),files=images.loading()||images.pending();
  const noTurn=ticket && !ready && !activeTurn && (text.value.trim()||images.has());
  const waiting=queued||sending||files||later||noTurn;
  if(!waiting){clearTimeout(waitClock);waitClock=null;slow=false;}
  else if(!waitClock)waitClock=setTimeout(()=>{slow=true;sendWait();},40000);
  const note=slow?(posted?tr`Save unconfirmed. Check the chat for the message. Do not resend.`:
    files?tr`Attachment not ready. Draft kept. Check upload progress.`:
    voice.current()?tr`Speech not transcribed yet. Draft kept. Check recording status.`:
    noTurn?tr`Current task unconfirmed. Draft kept. Check controller status.`:
    checking||!ticket||later?tr`Still waiting for a connection. Draft kept. Check the network.`:
    tr`Translation incomplete. Draft kept. Check translation status.`):
    restored&&number&&!sending?tr`Unconfirmed draft restored. Check the chat for a receipt before sending.`:"";
  if(box.textContent!==note)box.textContent=note;
}
function controls(){
  updateRecording();
  if(!sending && !text.value.trim() && !images.has())number="";
  unsent?.save();
  if(later && !sending && (later.mark!==written() || later.picked.some(file=>!images.list().includes(file))))forgo();
  const busy=!!activeTurn;
  stopping(canStop?activeTurn:"",!!ticket&&!sending&&!stale,standing);
  images.update(supportsImages && !stale,sending);
  const draftReady=voice.current()?voice.listening():!!text.value.trim()||images.has();
  // A click during the short connection check counts: submit() waits for the result.
  put(send,{disabled:images.undecided() || images.loading() || sending || queued || !draftReady || (!checking && !(gone && !stale) && (!ticket || (!ready && !busy))),
    textContent:sending?tr`Sending…`:tr`Send ↑`,title:busy?tr`Add to the task in progress`:tr`Send message`});
  put(model,{disabled:savingEffort || sending || !ready && !standing || !Object.keys(models).length});
  put(effort,{disabled:model.disabled || !model.value || effort.options.length<2});
  put(quickEffort,{disabled:effort.disabled});
  put(soon,{hidden:!waiting,textContent:ai?tr`Awaiting confirmation`:panel.dataset.agent==="Codex"?tr`Next turn`:tr`When idle`});
  put(quickModel,{disabled:savingEffort||sending});
  put(mic,{disabled:sending || (!voice.current() && (queued || !ticket || stale))});
  put(again,{disabled:sending || checking});
  // The draft stays editable while speaking. The owner's own edits win.
  put(text,{readOnly:sending});
  sendWait();
  if(later && !send.disabled && !checking && ticket)queueMicrotask(resume);
}
function updateLevels(selected=""){
  const opts=models[model.value]?.levels||[];
  effort.replaceChildren(...(standing?[]:[new Option(model.value?tr`Default`:tr`Keep as is`,"")]),
    ...opts.map(id=>new Option(levels[id]||id,id)));
  if(opts.includes(selected))effort.value=selected;
  liveEffort.hidden=!(standing && opts.length>1);
  panel.classList.toggle("tuned",!liveEffort.hidden);
  quickModel.hidden=Object.keys(models).length<2;
  quickModel.textContent=(models[model.value]?.label||tr`Model`)+" ▾";
  quickModel.title=tr`Choose model`;
  if(!liveEffort.hidden){
    quickEffort.replaceChildren(...opts.map(id=>new Option(levels[id]||id,id)));
    quickEffort.value=effort.value;
  }
  controls();
}
function settings(){
  if(customized)return;
  model.value=Object.hasOwn(models,currentModel)?currentModel:"";
  updateLevels(currentEffort);
  const badge=panel.querySelector(".receiver>span:not(.portrait)");
  if(standing && badge)badge.textContent=(models[currentModel]?.label||"Claude")+" · "+(levels[currentEffort]||currentEffort);
}
// A connected agent opts in by advertising the actual choices its runner can
// apply. Keep its revision separate from model/effort and from the chat id.
let projectEngine=null;
function projectSettings(next,force=false){
  if(!ai||!force&&savingEffort||!next&&!projectEngine)return;
  if(!force&&next&&next.revision===projectEngine?.revision&&next.waiting===projectEngine.waiting)return;
  const pending=projectEngine?.waiting;
  projectEngine=next||null;
  panel.dataset.tunable=next?"yes":"no";
  const button=$(".receiver");
  if(button)button.title=name+" · "+(next?tr`the model, reasoning effort and picture size`:tr`the picture size`);
  const explanation=$(".project-controls-note");
  if(explanation)explanation.hidden=!!next;
  if(!next){
    choicesBox.remove();
    standing=waiting=customized=false;
    models={};currentModel=currentEffort="";
    model.replaceChildren();updateLevels();return;
  }
  const extra=$(".extraTools");
  if(extra&&!extra.contains(choicesBox))extra.prepend(choicesBox);
  models=next.models;standing=true;customized=false;
  currentModel=next.model;currentEffort=next.effort;waiting=next.waiting;
  model.replaceChildren(...Object.entries(models).map(([id,m])=>new Option(m.label,id)));
  settings();
  if(pending&&!waiting)hint(tr`The project confirmed the new settings.`,true);
}
function current(data){
  duty(data.duty);
  if(!data.standing)return false;
  const changed=!standing || currentModel!==data.model || currentEffort!==data.effort;
  standing=true;
  currentModel=data.model;
  currentEffort=data.effort;
  if(waiting && !data.waiting && !ai && panel.dataset.agent!=="Codex")hint(tr`The new model settings are active. The chat goes on where it was.`,true);
  waiting=data.waiting;
  if(changed||(!waiting&&!liveEffort.hidden&&!liveEffort.querySelector("small").hidden)){
    settings();
    if(data.model && (!Object.hasOwn(models,data.model) || data.effort && !(models[data.model]?.levels||[]).includes(data.effort)))check();
  }
  return true;
}
async function choose(){
  const picked=[model.value,effort.value||currentEffort];
  if(savingEffort)return;
  savingEffort=true;
  model.disabled=effort.disabled=quickEffort.disabled=true;
  try{
    const saved=await api("engine","POST",{space:target,model:picked[0],effort:picked[1],seen:projectEngine?.revision||currentModel+"/"+currentEffort});
    if(projectEngine)projectSettings(saved,true);
    else{current({...saved,standing:true});settings();}
    // The inline selector already shows the saved level and whether it is pending.
    if(!ai&&panel.dataset.agent!=="Codex")hint(tr`Changed to ${models[saved.model].label}`+" · "+tr`${levels[saved.effort]}.${saved.waiting?tr` It switches once the current work is done, and the chat is kept.`:""}`);
  }catch(err){hint(err.message);settings();if(err.status===409)check();}
  savingEffort=false;
  controls();
}
// One line over the conversation: while work goes on, or when the connection has not come back by itself for a while.
const head=$(".chat-head"), PATIENCE=6000;
let broken=0;
const admit=()=>{head.hidden=again.hidden=false;};
function line(offline){
  if(offline && broken && !stale)return;
  clearTimeout(broken);
  broken=0;
  put(head,{hidden:offline || ready});
  put(again,{hidden:true});
  if(offline)stale?admit():broken=setTimeout(admit,PATIENCE);
}
function delivery(data){
  if("nobody" in data){
    const box=$(".nobody"),now=JSON.stringify(data.nobody);
    if(box.dataset.now!==now){
      box.dataset.now=now;box.textContent="";
      if(data.nobody)import("./shown.js").then(({nobody})=>{if(box.dataset.now===now)box.innerHTML=nobody(data.nobody,target);});
    }
  }
  if(!("deliveryWait" in data))return;
  const box=$(".delivery-wait"),text=delays[data.deliveryWait]||"";
  if(box.textContent!==text)box.textContent=text;
}
function state(given, turn){
  const value=given==="active"||given==="idle"?given:say(given,tr`Controller offline. Chat not updated. Check controller status.`);
  activeTurn=canSteer && value==="active" && turn?turn:"";
  ready=value==="idle";
  const offline=!ready && value!=="active";
  if(offline)observeSession(target,{state:"offline"});
  const here=$("#presence"),sayState=ready?linkFor(target)?.text||(tr`Connected`+" · "+tr`in sync with the app`):activeTurn?tr`Busy. You can add something any time`:value==="active"?tr`Checking the task. You can start a draft`:value;
  if(here.textContent!==sayState)here.textContent=sayState;
  put(here.dataset,{state:offline?"offline":ready?"ready":"busy"});
  line(offline);
  if(!welcome.hidden){
    const title=offline?tr`Connection failed. Chat not updated. Check the network.`:tr`Chat with ${name}`;
    const body=offline?value+(stale?"":(english?" ":"")+tr`It reconnects by itself.`):tr`Loading the chat…`;
    if(welcomeTitle.textContent!==title)welcomeTitle.textContent=title;
    if(welcomeText.textContent!==body)welcomeText.textContent=body;
  }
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
  came();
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
    $("#presence").textContent=tr`Sync interrupted. Messages not updated. Reconnecting. Please wait.`;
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
    if(!res.ok)throw new Error(say((await res.json())?.error,tr`Sync connection failed. Messages not updated. Wait for reconnection.`));
    for await(const data of events(res)){
      if(active!==observer)return;
      if(quiet){quiet=false;clearTimeout(blocked);}
      if(data.error)throw new Error(say(data.error,tr`Sync interrupted. Messages not updated. Reconnecting. Please wait.`));
      delivery(data);
      decisionsForChat.update(data);
      if(data.state || data.syncedAt || data.contextStats || data.duty)observeSession(target,data);
      if(data.duty||data.agent)identify();
      if("newSince" in data)feed.began(data.newSince);
      showHandover(data.bridgeChange);
      if(ai&&"bridgeEngine" in data)projectSettings(data.bridgeEngine);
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
                if(!res.ok)throw new Error(say((await res.json())?.error,tr`Submission unconfirmed. Check the latest record.`));
                if(box.dataset.ready===ready)box.replaceChildren();
              }catch(error){hint(error.message);start.disabled=false;}
            };
            box.append(tr`Ready for a new session`+" ",start);
          }
        }
      }
      if("canStop" in data)canStop=data.canStop;
      if(data.state)state(data.state,data.activeTurn);
      // The switcher reads the latest note of busy controllers.
      if(background && !agent && data.state==="active" && !globalThis.navigator?.connection?.saveData)loadLatest();
      if(data.notice)hint(say(data.notice));
      if(data.turns || data.background){
        if(data.turns)showLatest(data);
        if(data.background && panel.isConnected)loadLatest();
        welcomeText.textContent=agent?about||tr`Just type.`:agentFor(target)==="Claude"?tr`Type to contact ${name}.`:tr`Desktop and web chats sync here.`;
        if(!data.standing&&!projectEngine){
          currentModel=data.model||"";
          currentEffort=data.effort||"";
          settings();
        }
      }
      current(data);
      if(data.taskLinks)feed.tasks(data.taskLinks);
      if(data.passed)feed.passed(data.passed);
      if(data.turn){
        if(data.message)track(data.turn,data.message);
        feed.live(data);
      }
      if(data.catchup?.length && data.activeTurn){
        feed.live({turn:data.activeTurn,messages:data.catchup});
      }
      if((data.turn && !data.delta) || data.turns || data.catchup?.length)put(latest,{hidden:feed.nearEnd()});
    }
  }catch(err){
    if(active!==observer)return;
    delay=5000;
    state(err.name==="Error" && err.message?err.message:tr`Sync interrupted. Messages not updated. Reconnecting. Please wait.`);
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
  delivery({deliveryWait:null,nobody:null});
  ticket="";
  gone=false;
  images.forget();
  disconnect();
  voice.stop(true);
  resetFeed();
  document.dispatchEvent(new CustomEvent("replaced",{detail:target}));
  return tr`Connection changed. Saved drafts kept. Press Retry to reload.`;
}
// The owner took this chat out of the list. Its draft stays stored for the day it comes back.
function leave(){
  forgo();
  stale=true;
  ticket="";
  disconnect();
  voice.stop(true);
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
  const hung=new AbortController(),deadline=setTimeout(()=>hung.abort(),15000);
  try{
    const started=Date.now(),request=post("status",lazy && binding && Object.keys(models).length?{renew:true}:{},hung.signal);
    if(!observer && !backoff && visible())release=lane.prepare?.();
    const res=await request;
    syncClock(res,started);
    if(stale)return;
    refused=res.status===401 || res.status===403;
    if(refused){forgo();disconnect();resetFeed();delivery({deliveryWait:null,nobody:null});}
    const data=await res.json();
    if(stale)return;
    duty(data.duty);
    if(!res.ok){
      if(data.duty){observeSession(target,{...(data.duty.offered&&data.duty.name?{agent:data.duty.name}:{}),duty:data.duty});identify();}
      throw new Error(say(data?.error,tr`Controller offline. Chat not updated. Check controller status.`));
    }
    if(binding && binding!==data.binding)throw new Error(replaced());
    delivery(data);
    binding=data.binding;
    if(boot && boot!==data.boot){
      // The Hub restarted. The conversation is the same, but its old file keys and cursors are gone.
      disconnect();
      resetFeed();
    }
    boot=data.boot;
    showHandover(data.bridgeChange);
    observeSession(target,data);
    identify();
    canSteer=data.canSteer===true;
    canStop=data.canStop===true;
    supportsImages=data.media===true;
    lazy=data.lazy===true;
    if(ai&&"bridgeEngine" in data)projectSettings(data.bridgeEngine);
    if(!projectEngine){
    const chosen=model.value;
    if(!data.renewed || Object.keys(data.models||{}).length)models=data.models;
    standing=data.standing===true;
    model.replaceChildren(...(standing?[]:[new Option(tr`Keep as is`,"")]),
      ...Object.entries(models).map(([id,m])=>new Option(m.label,id)));
    if(standing){currentModel=data.model;currentEffort=data.effort;waiting=data.waiting;settings();}
    else if(Object.hasOwn(models,chosen))model.value=chosen;
    else if(chosen)hint(tr`Previous model unavailable. No switch made. Check current settings.`);
    if(!standing)updateLevels(effort.value);
    }
    ticket=data.ticket;
    if(data.canFind)panel.dataset.find="1";
    backoff=0;
    gone=false;
    presence();
    state(data.state,data.activeTurn);
    watch();
  }catch(err){
    disconnect();
    // A recording goes on by itself and asks for a new ticket until the server is back.
    ticket="";
    came();
    gone=!refused && err.name!=="Error";
    backoff=refused?60000:gone?Math.min(30000,backoff*2||3000):3000;
    state(err.name==="Error"?err.message:tr`Connection failed. Chat not updated. Try again later.`);
  }finally{
    clearTimeout(deadline);
    release?.();
    checking=false;
    controls();
    resume();
    if(!stale && visible())timer=setTimeout(check,ticket?120000:backoff||3000);
  }
}
const HISTORY_WAIT=30000;
async function read(fields,signal){
  if(!ticket)await checked;  // A message link can arrive before the first status.
  if(!ticket||stale||!panel.dataset.find||signal.aborted)throw new Error();
  const res=await post("history",{...fields,ticket},signal);
  if(!res.ok||stale)throw new Error();
  const data=await res.json();
  if(stale||!Array.isArray(data.rows))throw new Error();
  return data;
}
async function loadLatest(){
  if(!background || !ticket || stale || fetching || hydrated)return;
  // The first visible watch carries the page. Keep the finite request for a separate connection.
  if(panel.isConnected && visible() && !sending && observer && lane.shared?.()){
    const old=observer;observer=null;old.abort();
    return watch();
  }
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
    hint(tr`History unavailable. Current messages kept. Wait for automatic retry.`,true);
    setTimeout(()=>{if(visible()&&panel.isConnected)loadLatest();},5000);
  }finally{clearTimeout(limit);if(active===fetching)fetching=null;}
  if(hydrated && background && !stale && (high || standing || ai)){
    background=false;
    if(observer){const old=observer;observer=null;old.abort();}
    watch();
  }
}
earlier.onclick=()=>{
  const {cursor,around}=earlier.dataset;
  if(!panel.dataset.find||!around)return loadEarlier();
  const withFiles=()=>{if(cursor===earlier.dataset.cursor&&!stale)loadEarlier();};
  document.dispatchEvent(new CustomEvent("readchat",{detail:{target,around,withFiles}}));
};
async function loadEarlier(){
  earlier.disabled=true;
  const cursor=earlier.dataset.cursor;
  try{
    const res=await post("history",{ticket,cursor},AbortSignal.timeout?.(HISTORY_WAIT));
    if(cursor!==earlier.dataset.cursor)return;
    // The Hub has restarted, for example. The same button would never work again, and the answer says what does.
    if(res.status===409)return hint(say((await res.json())?.error,tr`Older messages unavailable. Current messages kept. Tap again.`));
    if(!res.ok)throw new Error();
    for await(const data of events(res)){
      if(data.error)throw new Error();
      if(data.turns && !stale && cursor===earlier.dataset.cursor)feed.page(data,true);
    }
  }catch{hint(tr`Older messages unavailable. Current messages kept. Tap again.`);}
  finally{earlier.disabled=false;}
}
let atEnd=true;
log.onscroll=()=>{atEnd=feed.nearEnd();put(latest,{hidden:atEnd});};
// The keyboard of a phone takes the lower half. Whoever reads the end keeps seeing it.
new ResizeObserver(()=>{if(atEnd)feed.scroll();}).observe(log);
latest.onclick=feed.scroll;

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
      // Fetch sends the pictures with the text. Show elapsed time until the first reply.
      let res,pulse;
      if(body.images?.length){
        const start=performance.now();
        pulse=setInterval(()=>hint(tr`Sending pictures · ${Math.floor((performance.now()-start)/1000)} s elapsed…`),5000);
      }
      try{res=await post("send",{...body,request:number},hung.signal);}
      finally{clearInterval(pulse);}
      if(res.status===423&&pause){
        // Another writer held the database and nothing was stored. The number stays the same, so it cannot arrive twice.
        await new Promise(resolve=>setTimeout(resolve,pause));
        continue;
      }
      // The ticket was used by the try before, whose answer did not come.
      if(res.status===409&&tried){yield {uncertain:true};return;}
      if(res.status===401||res.status===403){
        // A refusal can have an empty or interrupted body. Never retry it.
        yield {error:(await res.json().catch(()=>null))?.error||tr`Submission unconfirmed. Check the latest record.`};
        return;
      }
      if(!res.ok){
        const error=(await res.json())?.error;
        yield error?{error}:{uncertain:true};
        return;
      }
      let heard=false;
      for await(const data of events(res)){
        // The short receipt stream can hang after acceptance. No heartbeat may extend that wait.
        if(heard && canSteer && !number)continue;
        clearTimeout(clock);
        // A restart can cut the stream after a heartbeat or even after acceptance, before EOF.
        if(data.accepted || data.already)number="";
        if(number || canSteer)clock=setTimeout(()=>hung.abort(),number?limit:SILENT);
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
    hint(tr`Connection lost. Delivery unconfirmed. Wait for the automatic check.`);
    await new Promise(resolve=>setTimeout(resolve,pause));
  }
}
// A message that did not get out waits here for the network, as long as the page is open and nobody changes it. It then goes the usual
// way with the number it has, so it cannot arrive twice. `tries`: how often it went out by itself. `sent`: an earlier try may have arrived.
const TRIES=3;
const written=(speaking=false)=>JSON.stringify([speaking?null:prompts.unturned(text.value,own.kept.pairs),images.list().map(f=>f.name+"/"+f.size).sort(),images.look()]);
// The chat keeps its log across controller changes.
const knows=()=>standing||!!ai||agentFor(target)==="Claude";
function forgo(){
  later=null;
  $(".chat-wait").textContent="";
  $(".chat-back").hidden=true;
  sendWait();
}
$(".chat-back").onclick=()=>{
  const {sent}=later;
  forgo();
  hint(sent?offline():tr`Message not sent. Text still in the box. Check the chat.`);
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
    if(sending && images.pending()){hint(sent?offline():tr`Message not sent. Text still in the box. Check the chat.`);return;}
    if(tries>=TRIES || sent && !knows()){hint(sent?offline():tr`Not connected, so this has not been sent. Press “Send ↑” again once it is back.`);return;}
    later={mark:written(),picked:images.list().filter(f=>f instanceof File),tries,sent,expectedTurn};
    hint("");
    $(".chat-wait").textContent=sent?tr`No reply. Delivery unconfirmed. Wait for automatic retry on reconnect. It will not send twice.`:tr`Offline. Message not sent. Wait for automatic sending after reconnection.`;
    $(".chat-back").hidden=false;
  }
  if(gone && !stale && !voice.current()){hold(0);check();return;}
  // The files of a stored draft may still be on their way into the tray. The message never leaves without them.
  if(checking || images.pending()){
    const speaking=voice.current(),draft=written(speaking);
    // Restored placeholders can become files. A file already picked must stay the same object.
    const picked=images.list().filter(f=>f instanceof File);
    queued=true;
    panel.dataset.queued="1";
    controls();
    hint(tr`Checking the connection, then sending…`);
    await checked;
    const refused=ticket && !stale && await images.settled();
    queued=false;
    delete panel.dataset.queued;
    const replaced=picked.some(file=>!images.list().includes(file));
    if(!refused && (replaced || speaking!==voice.current() || draft!==written(speaking))){
      hint(tr`Message not sent. Text still in the box. Check the chat.`);
      controls();
      return;
    }
    if(refused || images.undecided()){controls();return;}  // The picker has said why.
  }
  const complete=()=>{
    if(images.whole())return true;
    hint(tr`Attachment not ready. Message not sent. Check attachment status.`);
    return false;
  };
  if(ticket && !stale && !complete()){controls();return;}
  sending=true;
  controls();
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
      hint(tr`Only a title was entered. Write a message before sending.`);
      if(document.activeElement===send || document.activeElement===document.body)text.focus();
      return;
    }
    try{await own.ready();}catch(err){if(err.away)hold(tries);else hint(err.message);return;}
    if(tries && !visible()){hold(tries-1);return;}
    if(changed()){hint(tr`The task has changed, so the message was not sent. Please check the draft.`);return;}
    const said=own.said(),message=whole();
    if(message.length>text.maxLength){hint(tr`Text too long with images. Nothing sent. Shorten the draft.`);return;}
    if(!message && !images.has())return;
    if(!complete())return;  // Added while the words were turned into English.
    const attachments=images.values(),files=images.files();
    const override=customized && !expectedTurn;
    posted=true;
    restored=false;
    sendWait();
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
      if(data.error){hint(say(data.error,tr`Submission unconfirmed. Check the latest record.`));return;}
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
        }else if(message&&/^m\d+$/.test(data.turn))feed.accepted(data.turn,message,said||"");  // The server looks for new rows once a second. The owner sees it now.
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
      posted=false;
      recheck=false;
      check();
    }
    controls();
  }
}
mic.onclick=()=>{
  if(voice.current()){voice.stop();return;}
  if(recording && recording!==target){
    hint(tr`Another chat is recording. New recording not started. Finish the first recording.`);
    return;
  }
  if(ticket && !sending && visible())voice.start();
};
$("#check").onclick=()=>{
  // Another conversation answers now. Only a fresh page may show it.
  if(stale)return document.querySelector("#refresh").click();
  disconnect();lazy=false;check();
};
model.onchange=()=>{
  if(standing){
    if(projectEngine)updateLevels(currentEffort);
    choose();
  }else{customized=true;updateLevels();}
};
effort.onchange=()=>{if(standing)choose();else customized=true;};
text.oninput=()=>{
  if(!voice.current() && !sending)hint("");
  controls();
};
text.onpaste=e=>{
  // A textarea with maxlength silently clips a long paste. Leave the previous draft intact.
  const paste=e.clipboardData?.getData("text/plain")?.replace(/\r\n?/g,"\n");
  if(paste && text.value.length-(text.selectionEnd-text.selectionStart)+paste.length>text.maxLength){
    e.preventDefault();
    hint(tr`Paste would exceed 16000 characters. Nothing pasted. Send in parts.`);
  }
};
text.onkeydown=e=>{
  if(e.key==="Enter" && (e.ctrlKey || e.metaKey) && !e.isComposing)submit(e);
};
// A tap must not take the focus from the field, or the keyboard closes. Once Send is disabled a second tap goes to the row around it
// (phone.css). Keep the normal click and keyboard submit.
$("form").onmousedown=e=>{
  if(document.activeElement===text && matchMedia("(pointer:coarse)").matches && (e.target===send || e.target===send.parentElement))e.preventDefault();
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
  state(tr`Offline. Updates paused. Wait for automatic reconnection.`);
  clearTimeout(broken);
  admit();
  timer=setTimeout(check,3000);
});
window.addEventListener("online",()=>{backoff=0;clearTimeout(retry);check();});
window.addEventListener("pageshow",e=>{if(e.persisted)check();});
function warn(reason){
  const line=$(".draft-risk");
  if(line.dataset.reason===reason)return;
  line.dataset.reason=reason;
  line.textContent=({saving:tr`Saving files on this device. Wait before reloading.`,limit:tr`Files exceed 64 MiB. Only some can be kept locally. Avoid reloading.`,
    full:tr`Device full. Files were not saved. Keep this page open.`,files:tr`Could not save files on this device. Avoid reloading.`,
    text:tr`Could not save this draft on this device. Keep this tab open and avoid reloading.`})[reason]||"";
}
unsent=chatDraft("chat/"+target,text,{images,warn,number:{get:()=>number,set:value=>{number=value;restored=!!value;}}});
const blocksReload=allowSaved=>images.has()&&(!allowSaved||!images.canReload()||!unsent.filesKept());
return {panel,check,read,leave,blocksReload,arrived,warm:loadLatest,scroll:()=>{feed.scroll();loadLatest();}};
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
export const arrived=target=>chats.get(target)?.arrived;
// The first page of a chat that is not open, so that it stands there at once when it is opened.
export const warm=target=>chats.get(target)?.warm();
export const readChat=(target,fields,signal)=>chats.get(target).read(fields,signal);
export const attachmentsBlock=allowSaved=>[...chats.values()].some(c=>c.blocksReload(allowSaved));
export function chat(target="host"){
  const entry=chats.get(target);
  if(!entry)return document.createTextNode(tr`Controller not registered. Not connected. Check the controller list.`);
  requestAnimationFrame(()=>{paintSessions();entry.scroll();});
  return entry.panel;
}
