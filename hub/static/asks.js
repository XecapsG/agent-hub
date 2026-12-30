// Decisions: open questions and choices from `bin/hub ask`, and open decisions on the boards.
// Several can be answered first and sent together. Permission requests stay in their own dialog.
import {serverNow} from "./clock.js";
import {english,many,say,tr} from "./lang.js";
import {ago,api,esc,when} from "./ui.js";
import {dictation} from "./dictation.js";
import * as prompts from "./prompts.js";
import {gallery} from "./pictures.js";
import {all,forget,ready as others,write} from "./drafts.js";
import {inChinese,other,ownFirst,ownFold as asTold,toRead,whenShown} from "./shown.js";

// Unsent answers survive another page, a refresh and a new version of this page. See drafts.js.
const drafts=new Map(),reopening=new Map();
// A poll and the Undo reply can finish on different visits to the same list.
let requested=0,undone=0,visits=0;
function keep(key,draft){
  const empty=draft.choice==null&&!draft.words.trim()&&!draft.undo;
  if(empty)drafts.delete(key);
  else drafts.set(key,draft);
  write("decide/"+key,empty?null:draft);
}
// Sent, thrown away or answered elsewhere.
const drop=key=>{drafts.delete(key);forget("decide/"+key);};
// Back can restore a fresh copy of this draft and let the owner edit it during the post.
const sameDraft=(a,b)=>a===b||a&&b&&a.words===b.words&&a.choice===b.choice&&ownOf(a)===ownOf(b);
function dropSent(node){
  const key=node.dataset.key;
  if(!node.draft||!sameDraft(drafts.get(key),node.draft))return;
  drop(key);
  if(!node.isConnected){
    const current=document.querySelector(`.dc-card[data-key="${key}"]`);
    if(!sameDraft(current?.draft,node.draft))return;
    node=current;
  }
  // The card can outlive a slow or failed refresh. A new answer starts empty.
  node.draft=null;
  const text=node.querySelector("textarea");
  text.value="";
  text.dispatchEvent(new Event("input"));
}
const microphone='<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" aria-hidden="true"><rect x="8.8" y="2.8" width="6.4" height="11.6" rx="3.2" fill="currentColor" fill-opacity=".17"/><path d="M5.3 11.2a6.7 6.7 0 0 0 13.4 0M12 17.9V21M9 21h6"/></svg>';
// The same dictation as in a chat, for one answer field. Its ticket comes from the host's gateway.
let voice=null;
function speak(text,mic,hint,about){
  if(voice?.current()){const own=voice.mic===mic;voice.stop();if(own)return;hint(tr`Last recording finishing. New recording not started. Tap Record again shortly.`);return;}
  if(!document.querySelector("#recording").hidden)return hint(tr`Chat recording in progress. New recording not started. Finish that recording first.`);
  const way=prompts.gate(about),own=prompts.tongueOf(text);
  voice={mic,...dictation({text,mic,hint,controls(){},...way,turned:own.turned,wanted:own.wanted})};
  way.renew();
  voice.start();
}
// What the owner said, where a draft holds English that was made from it.
const ownOf=({words,tongue})=>{const own=prompts.unturned(words,tongue?.pairs).trim();return own===words.trim()?"":own;};
const keyOf=item=>item.key||String(item.id),aboutOf=({space,seat,question})=>({space,seat,question});

// Shorten the displayed text only. Translation and the full card use the original question.
function preview(text){
  const first=text.trim().split(/(?<=[\u3002\uff01\uff1f])|(?<=[.!?])\s+|\n/u,1)[0];
  const chars=Array.from(first);
  return chars.length>90?chars.slice(0,89).join("").trimEnd()+"…":first;
}

export async function asksPage(body,{space,entry="",projects,name,agent,link,post,toast,count,native,openNative,say:tellChat}){
  const visit=++visits;
  body.innerHTML=`<button type="button" class="dc-native soft" hidden></button><div class="dc-refresh" role="status"></div><div class="dc-open"></div>
    <details class="rp-old dc-later" hidden><summary></summary><div></div></details>
    <details class="rp-old dc-resolved" hidden><summary></summary><div></div></details>
    <details class="rp-old dc-done" hidden><summary></summary><div></div></details>
    <div class="dc-bar" hidden><span></span><button type="button" class="primary">${tr`Send all`}</button></div>`;
  const [open,later,done,bar,permits]=[".dc-open",".dc-later",".dc-done",".dc-bar",".dc-native"].map(s=>body.querySelector(s));
  const resolved=body.querySelector(".dc-resolved");
  let data,drawn="",doneDrawn="",showingHeld=false,sending=false;
  const mine=items=>items.filter(i=>!space||i.space===space);
  // A poll can reopen a card while another field has focus. Wait for its own field before including it.
  const ready=()=>[...nodes()].filter(node=>{
    const key=node.dataset.key,item=itemOf(key);
    return item&&!item.later&&node.revision===item.revision&&node.draft&&!drafts.get(key)?.reviewed&&drafts.has(key)&&open.contains(node)&&prompts.tongueOf(node.querySelector("textarea"));
  });
  const itemOf=key=>[...data.asked,...data.boards].find(i=>keyOf(i)===key);
  const canTell=s=>!!s&&(Object.hasOwn(projects,s)||!!agent(s));
  // Written for a question that is no longer open: answered in another window, or taken back. A board that cannot be read just now says nothing.
  function stranded(){
    const found=[];
    for(const [key,draft] of drafts){
      if("undo" in draft||itemOf(key)||(draft.about?data.unread.includes(draft.about.space):data.unread.length))continue;
      const past=data.decided.find(i=>key.length===64?i.board===key:i.id===Number(key)),words=draft.words.trim();
      // Only a click, or the answer has arrived after all and the page did not hear of it.
      const said=ownOf(draft);
      if(!words||(past?.said||past?.words.trim())===(said||words))drop(key);
      else if(!space||!draft.about||draft.about.space===space)found.push({key,words,said,...draft.about,past:past&&[inChinese(past.choice,past.seat||past.space)||past.choice,ownFirst(past.words,past.said)].filter(Boolean).join(tr`. `)});
    }
    return found;
  }
  const left=item=>`<article class="rp-card dc-card dc-gone" data-gone="${esc(item.key)}" data-space="${esc(item.space||"")}">
      <div class="rp-where"><b>${esc(item.space?name(item.space)+agent(item.seat):"")}</b></div><h3>${item.question?toRead(item.question,item.seat||item.space):esc(tr`A question that is no longer here`)}</h3>
      <p class="dc-until">${item.past?tr`This was answered in another place: ${esc(item.past)}`:tr`Already answered or withdrawn by the controller. No further answer needed.`}</p>
      <p><span class="ta-how">${tr`What you wrote, not sent yet`}</span><span class="dc-own">${esc(ownFirst(item.words,item.said))}</span></p>${asTold(item.words,item.said)}
      <div class="rp-links"><span class="dc-acts"><button type="button" data-drop>${tr`Discard draft`}</button><button type="button" data-copy>${tr`Copy`}</button>${canTell(item.seat)?`<button type="button" data-tell>${tr`Put it into the chat`}</button>`:""}</span></div></article>`;
  const nodes=()=>body.querySelectorAll("[data-key]");

  const option=(draft,value,text,note="")=>`<button type="button" class="dc-option" data-choice="${value}" aria-pressed="${draft?.choice===value}"><span>${text}</span>${note?`<i>${note}</i>`:""}</button>`;
  // Quiet, and only a fact: nothing is closed by itself, and no answer is never a yes.
  const waited=item=>{const at=item.key?item.asked:item.at;return at?Math.floor((serverNow()/1000-at)/86400):0;},late=item=>!!item.until&&item.until<serverNow()/1000;
  const aged=item=>{const days=waited(item);return days>=3?`<i class="dc-aged">${tr`open for ${days} days`}</i>`:"";};
  // An address in the words is no link by itself, because the words may be a translation. So each stands below as one.
  const ways=item=>{
    const said=[item.question,item.why,item.waits,item.meanwhile,...(item.options||[]),...item.notes.filter(n=>!n.owner).map(n=>n.text)].join("\n");
    const all=new Set((said.match(/https:\/\/[^\s<>()\[\]"'`\u3000-\u9fff\uff00-\uffef]+/g)||[]).map(to=>to.replace(/[.,;:!?*]+$/,"")));
    for(const [,path] of said.matchAll(/(?:^|[\s(`\u3000-\u9fff\uff00-\uffef])(#settings(?:\/cloud|\/locks(?:\/[a-z0-9-]+)?)?)(?=$|[\s)`.,;:!?\u3000-\u9fff\uff00-\uffef])/g))all.add(path);
    return all.size?`<div class="rp-ways">${[...all].map(to=>`<a class="rp-way" href="${esc(to)}"${to.startsWith("#")||to.startsWith(location.origin+location.pathname+"#")?"":' target="_blank" rel="noopener noreferrer"'}>${esc(to.replace(/^https:\/\//,""))}<i aria-hidden="true">↗</i></a>`).join("")}</div>`:"";
  };
  function card(item){
    const draft=drafts.get(keyOf(item)),own="ask/"+keyOf(item),about=item.seat||item.space,t=text=>toRead(text,about,{item:own}),question=t(item.question);
    return `<article class="rp-card dc-card${keyOf(item)===entry?" dc-wanted":""}" data-space="${item.space}" data-seat="${esc(about)}" data-key="${esc(keyOf(item))}">
      <details class="dc-detail"><summary><span class="rp-where"><b>${esc(name(item.space)+agent(item.seat))}</b></span><span class="dc-preview"></span></summary>
      <div class="rp-where"><small>${item.key?
        item.asked?tr`asked ${ago(item.asked)}`:tr`this card changed ${ago(item.changed)}`:tr`asked ${ago(item.at)}`}</small>${other(own)}</div>
      ${item.key?aged(item)&&`<div class="dc-tags">${aged(item)}</div>`:`<div class="dc-tags">${item.waits?`<i class="dc-now">${tr`Work is waiting`}</i>`:("<i>"+tr`No rush`+"</i>")}${item.costs?`<i class="dc-money">${tr`Costs money`} · ${t(item.costs)}</i>`:""}${item.public||item.kind==="public"?('<i class="dc-money">'+tr`Goes public on the internet`+"</i>"):""}
        ${item.kind==="spend"&&!item.costs?`<i class="dc-money">${tr`Costs money`}</i>`:""}
        ${item.kind==="admin"?`<i class="dc-money">${tr`Administrator step`}</i>`:""}
        ${item.kind==="delete"?`<i class="dc-money">${tr`Deletion or destructive change`}</i>`:""}
        ${item.kind==="choice"?`<i>${tr`Your choice`}</i>`:""}${item.notes.at(-1)?.owner===false?('<i class="dc-told">'+tr`New note`+"</i>"):""}${aged(item)}</div>`}
      <h3>${question}</h3>
      ${item.key?`<p class="ta-note">${tr`Board items may be outdated. Replies and “Never mind” go only to the project controller for updates.`}</p>`:""}
      ${item.waits?`<p class="dc-waits"><span class="ta-how">${tr`What is waiting`}</span>${t(item.waits)}</p>`:""}
      ${item.until?`<p class="dc-until" data-late="${late(item)}">${late(item)?tr`Wanted by ${esc(when(item.until))}, which has passed. Nothing was decided for you. It is still waiting.`:tr`Best answered by ${esc(when(item.until))}`}</p>`:""}
      ${item.why?`<p><span class="ta-how">${tr`Why you need to decide`}</span>${t(item.why)}</p>`:""}
      ${item.runs?.length?`<div class="dc-runs"><span class="ta-how">${tr`Paste into a terminal`}${item.machine?" · "+esc(item.machine):""}</span>${item.runs.map(run=>`<div><code>${esc(run)}</code><button type="button" class="soft" data-copy>${tr`Copy`}</button></div>`).join("")}</div>`:""}
      ${ways(item)}
      ${item.meanwhile?`<p><span class="ta-how">${tr`Until you answer`}</span>${t(item.meanwhile)}</p>`:""}
      ${item.notes.map(n=>`<p class="dc-note"><span class="ta-how">${n.owner?tr`You asked`:tr`Note from the controller`} · ${ago(n.at)}</span>${n.owner?esc(ownFirst(n.text,n.said)):t(n.text)}</p>${asTold(n.text,n.said)}`).join("")}
      ${item.notes.at(-1)?.owner?`<p class="dc-until">${tr`Your message goes to chat. This stays open for clarification.`}</p>`:""}
      ${item.pictures?.length?"<div data-gallery></div>":""}
      ${item.key||item.options.length?`<div class="dc-options" role="group" aria-label="${tr`Pick one`}">${item.key?option(draft,0,tr`Never mind`):
        item.options.map((text,n)=>option(draft,n+1,t(text),item.recommend===n+1?tr`Controller’s pick`:"")).join("")}</div>`:""}
      <div class="dc-words"><textarea rows="${item.options?.length?2:4}" maxlength="16000" aria-label="${tr`Write an answer or add something`}" placeholder="${item.options?.length?tr`Add details or write your own answer`:tr`Write your answer`}">${esc(draft?.words||"")}</textarea>
        <span class="dc-tongue"></span><button type="button" class="dc-mic" aria-pressed="false" aria-label="${tr`Voice input`}" title="${tr`Click to start speaking, click again to stop`}">${microphone}<span hidden></span></button></div>
      <div class="dc-under"><small class="dc-hint" role="status"></small><button type="button" class="soft dc-swap" hidden></button></div>
      <div class="rp-links">${item.tasks.map(t=>link(item.space,t)).join("")}<span class="dc-acts"><button type="button" class="dc-resolve">${tr`Resolved`}</button><button type="button" class="dc-put">${item.later?tr`Move back up`:tr`Later`}</button><button type="button" class="dc-back" title="${tr`Send your words to the controller. This does not count as an answer`}">${tr`Ask first`}</button><button type="button" class="primary dc-send">${tr`Send answer`}</button></span></div></details></article>`;
  }
  const taskLinks=(i,key)=>i.tasks?.length?`<div class="rp-links">${i.tasks.map(t=>link(i.space,t,"ask/"+key)).join("")}</div>`:"";
  function filed(item){
    const key=keyOf(item),about=item.seat||item.space,own={item:"ask/"+key},question=toRead(item.question,about,own);
    const state=item.resolved.state==="delivered"?tr`Delivered to the chat. No permission granted`:
      item.resolved.state==="stopped"?tr`Notice not delivered. Original kept. Reopen it.`:tr`Waiting for delivery to the chat`;
    return `<div class="dc-settled${key===entry?" dc-wanted":""}" data-review="${esc(key)}" data-space="${item.space}">
      <div><small>${esc(name(item.space)+agent(item.seat))} · ${esc(when(item.resolved.at))} · ${state}</small>${other(own.item)}
      <p>${question}</p>${taskLinks(item,key)}${drafts.has(key)?`<small>${tr`Your draft is saved here and was not sent.`}</small>`:""}</div>
      <button type="button" class="soft dc-reopen" data-revision="${item.revision}">${tr`Reopen`}</button></div>`;
  }
  function marks(){
    for(const node of nodes()){
      const draft=node.draft&&drafts.get(node.dataset.key),over=!itemOf(node.dataset.key)||!!itemOf(node.dataset.key).resolved;
      node.classList.toggle("dc-ready",!!draft&&!draft.reviewed);
      // What is written now would not be in what is on its way, and would go away with it.
      node.querySelector("textarea").readOnly=node.querySelector(".dc-mic").disabled=sending;
      node.querySelector(".dc-send").disabled=sending||over||!draft;
      node.querySelector(".dc-resolve").disabled=node.querySelector(".dc-put").disabled=sending||over;
      if(draft?.reviewed&&!over&&!node.querySelector(".dc-hint").textContent)
        node.querySelector(".dc-hint").textContent=tr`Draft restored. Send it separately or edit it to include it in Send all.`;
      node.querySelector(".dc-back").disabled=sending||over||!draft?.words.trim();
      if(over)node.querySelector(".dc-hint").textContent=tr`This was just answered in another place, or taken back. Your words are kept.`;
      for(const b of node.querySelectorAll("[data-choice]")){b.disabled=sending;b.setAttribute("aria-pressed",draft?.choice===Number(b.dataset.choice));}
    }
    for(const button of resolved.querySelectorAll(".dc-reopen"))button.disabled=sending;
    const n=ready().length;
    bar.hidden=!n;
    bar.firstElementChild.textContent=n>40?tr`${n} ready. Send some individually first. The limit is 40 per batch.`:tr`${n} chosen, not sent yet`;
    bar.lastElementChild.disabled=sending||n>40;
  }
  function saveFocus(box){
    const el=document.activeElement;
    if(!el||!box.contains(el))return null;
    const q=s=>String(s).replace(/["\\]/g,"\\$&");
    let find;
    if(el.dataset?.undo)find=()=>box.querySelector(`[data-undo="${q(el.dataset.undo)}"]`);
    else if(el.dataset?.turn)find=()=>box.querySelector(`[data-turn="${q(el.dataset.turn)}"]`);
    else{
      const host=el.closest("[data-key],[data-gone],[data-settled]");
      if(!host)return null;
      const pre=host.dataset.key?`[data-key="${q(host.dataset.key)}"]`:host.dataset.gone?`[data-gone="${q(host.dataset.gone)}"]`:`[data-settled="${q(host.dataset.settled)}"]`;
      const pick=el.dataset?.choice!=null?`[data-choice="${q(el.dataset.choice)}"]`:el.dataset?.go!=null?`[data-go="${q(el.dataset.go)}"]`:
        ["[data-drop]","[data-tell]",".dc-send",".dc-back",".dc-put",".dc-resolve",".dc-mic",".dc-swap",".tongue"].find(s=>el.matches(s));
      if(pick)find=()=>box.querySelector(`${pre} ${pick}`);
      else{
        const list=["[data-copy]",".rp-picture","summary"].find(s=>el.matches(s));
        if(!list)return null;
        const at=[...host.querySelectorAll(list)].indexOf(el);
        find=()=>box.querySelectorAll(`${pre} ${list}`)[at];
      }
    }
    return ()=>{const target=find();if(target&&!target.disabled)target.focus({preventScroll:true});};
  }
  // Cards an Undo has brought back. A poll may have drawn them folded before the words were here again.
  const returned=new Set();
  function draw(){
    if(visit!==visits||shown<=undone)return;
    const asked=mine(data.asked).filter(i=>!i.later&&!i.resolved),boards=mine(data.boards).filter(i=>!i.later&&!i.resolved),put=[...mine(data.asked),...mine(data.boards)].filter(i=>i.later&&!i.resolved);
    const reviewed=mine([...data.asked,...data.boards]).filter(i=>i.resolved).sort((a,b)=>b.resolved.at-a.resolved.at);
    const lost=stranded(),state=JSON.stringify([undone,asked,boards,put,reviewed,data.unread,lost,[...asked,...boards,...put].map(i=>[waited(i),late(i)])]);
    let refocus=null;
    // Never take the field away while the owner types or speaks.
    if(state!==drawn&&!sending&&!body.querySelector("textarea:focus,.dc-mic[aria-pressed=true]")){
      refocus=open.contains(document.activeElement)||later.lastElementChild.contains(document.activeElement)?saveFocus(body):null;
      drawn=state;
      const expanded=new Map([...nodes()].map(node=>[node.dataset.key,node.querySelector(".dc-detail").open]));
      open.innerHTML=asked.map(card).join("")+(asked.length||boards.length?"":`<p class="empty">${tr`${space?projects[space]+(english?": ":" "):""}No decisions pending. Questions from controllers and agents appear here.`}</p>`)+
        (boards.length?`<h2 class="rp-day">${tr`From the task boards`} · ${boards.length}</h2>${boards.map(card).join("")}`:"")+lost.map(left).join("")+
        data.unread.filter(s=>!space||s===space).map(s=>`<p class="ta-note gold">${tr`Board unreadable. Content not updated. Reload later.`}</p>`).join("");
      resolved.hidden=!reviewed.length;
      resolved.firstElementChild.textContent=tr`Resolved`+" · "+reviewed.length;
      resolved.lastElementChild.innerHTML=reviewed.map(filed).join("");
      later.hidden=!put.length;
      later.firstElementChild.textContent=`${tr`Later`} · ${put.length}`;
      later.lastElementChild.innerHTML=put.map(card).join("");
      for(const item of [...asked,...put])if(item.pictures?.length)
        body.querySelector(`[data-key="${item.id}"] [data-gallery]`).replaceWith(gallery("/asks/"+item.id,item.question,item.seat||item.space,item.pictures));
      for(const place of body.querySelectorAll(".dc-tongue"))place.replaceWith(...prompts.promptSwitch(place.closest("[data-seat]").dataset.seat));
      for(const node of nodes()){
        // The question may be gone when the owner writes the first word, so the card itself knows whose it is.
        const key=node.dataset.key,draft=drafts.get(key);
        const item=itemOf(key);
        node.querySelector(".dc-detail").open=returned.delete(key)||(expanded.get(key)??!!draft);
        const title=node.querySelector(".dc-preview");
        whenShown(title,item.question,node.dataset.seat,text=>{title.textContent=preview(text);},{item:"ask/"+key,now:true});
        node.about=aboutOf(item);
        node.revision=item.revision;
        node.draft=draft;
        if(draft&&!draft.about)keep(key,{...draft,about:node.about});
        prompts.tongue({text:node.querySelector("textarea"),swap:node.querySelector(".dc-swap"),kept:drafts.get(node.dataset.key)?.tongue,
        changed:()=>change(node,{}),hint:words=>{node.querySelector(".dc-hint").textContent=words;},...prompts.gate(node.dataset.seat)});
      }
    }
    marks();
    refocus?.();
    const settled=mine(data.decided),held=settled.filter(i=>i.state==="held");
    done.hidden=!settled.length;
    if(showingHeld!==!!held.length){
      showingHeld=!!held.length;
      done.open=showingHeld||!!done.querySelector(".dc-history")?.open;
    }
    const sum=(tr`Decided`+" · "+settled.length+(held.length?tr`, ${held.length} can still be undone`:""));
    if(done.querySelector("summary").textContent!==sum)done.querySelector("summary").textContent=sum;
    const place=i=>({chat:tr`Your chat reply, recorded by the controller`,held:serverNow()/1000-i.decided<data.hold+6?tr`Sending now`:tr`Chat offline. Message queued. Wait for automatic delivery.`,stopped:tr`Stopped by you.`,queued:tr`In the chat, waiting to be picked up`,sent:tr`Waiting for a receipt. Do not resend.`,delivered:tr`Delivered`})[i.state];
    const answers=items=>items.map(i=>{const own={item:"ask/"+i.id},about=i.seat||i.space,question=toRead(i.question,about,own);return `<div class="dc-settled${String(i.id)===entry?" dc-wanted":""}" data-space="${i.space}" data-settled="${i.id}"><div><small>${esc(name(i.space)+agent(i.seat))} · ${esc(when(i.decided))} · ${place(i)}</small>${other(own.item)}
      <p>${question}</p><p class="dc-answer">${[toRead(i.choice,about,own),esc(ownFirst(i.words,i.said))].filter(Boolean).join(tr`. `)}</p>${asTold(i.words,i.said)}${taskLinks(i,i.id)}</div>${["held","chat"].includes(i.state)?`<button type="button" class="soft" data-undo="${i.id}">${i.state==="held"?tr`Undo`:tr`That is not what I said`}</button>`:""}</div>`;}).join("");
    const older=settled.filter(i=>i.state!=="held");
    const list=answers(held)+(held.length&&older.length?`<details class="dc-history"><summary>${tr`Older records`} · ${older.length}</summary>${answers(older)}</details>`:answers(older));
    if(list!==doneDrawn){
      const historyOpen=done.querySelector(".dc-history")?.open;
      const back=saveFocus(done.lastElementChild);
      doneDrawn=list;
      done.lastElementChild.innerHTML=list;
      if(historyOpen&&held.length&&older.length)done.querySelector(".dc-history").open=true;
      back?.();
    }
  }
  // The server can remove the only copy even if its reply never reaches this tab.
  function takeOne(old){
    const key=old.board||String(old.id);
    if(reopening.has(key))return reopening.get(key);
    // Keep it out of Send All until we hear back. A new edit always wins.
    const copy=old.state!=="chat"&&!drafts.has(key)?answerDraft(old):null;
    if(copy)write("decide/"+key,copy);
    const pending=post("host",{undo:old.id,revision:old.revision},"decide").catch(err=>{
      if(copy&&err.status>=400&&err.status<500&&!drafts.has(key))write("decide/"+key,null);
      throw err;
    }).finally(()=>{
      reopening.delete(key);
      returned.add(key);
      undone=++requested;
      if(copy&&!drafts.has(key)){
        const saved=all("decide/"+key).find(([name])=>name==="decide/"+key);
        if(saved)drafts.set(key,saved[1]);
      }
    });
    reopening.set(key,pending);
    return pending;
  }
  function answerDraft(old){
    // Chinese that went out as it was does so again.
    const raw=!old.said&&prompts.state()==="on"&&prompts.chinese(old.words)?old.words.trim():"";
    return {choice:old.selected??null,undo:old.choice||"",words:ownFirst(old.words,old.said),about:aboutOf(old),
      tongue:{pairs:old.said?[[old.said,old.words]]:[],own:0,failed:raw,failedAt:raw?prompts.afterSwitch():0}};
  }
  // A slow poll must not erase choices for questions added by a newer one.
  const warning=body.querySelector(".dc-refresh");
  let shown=0,failed=0;
  // A failed refresh must not replace the result of a decision or its Undo button.
  async function refresh(){
    const pending=load(),turn=requested;
    try{await pending;}
    catch{
      failed=Math.max(failed,turn);
      if(visit===visits&&turn>shown&&turn>undone&&!warning.textContent)
        warning.textContent=tr`The list could not refresh. It will try again. Check your answers once it updates.`;
      draw();
    }
  }
  async function load(){
    const turn=++requested,next=await api("asks","GET",null,/^[1-9][0-9]{0,17}$/.test(entry)?{"X-Entry":entry}:{});
    if(visit!==visits||turn<=shown)return;
    if(turn<undone)return data?undefined:load();
    shown=turn;data=next;
    if(turn>failed&&warning?.textContent)warning.textContent="";
    // History names the choice. Only the open card knows its number.
    for(const [key,draft] of drafts)if("undo" in draft){
      const {undo,...saved}=draft,item=itemOf(key);
      if(!item&&data.unread.includes(saved.about.space))continue;
      if(undo&&item)saved.choice=item.key?0:item.options.indexOf(undo)+1||null;
      keep(key,saved);
    }
    // A restored draft can be sent deliberately. It cannot enter Send all before the owner edits it.
    for(const item of [...data.asked,...data.boards]){
      const key=keyOf(item),draft=drafts.get(key);
      // Filing and reopening elsewhere advances twice, even if this browser missed both events.
      if(draft&&!draft.reviewed&&(item.resolved||item.revision-draft.editedAtRevision>=2))
        keep(key,{...draft,reviewed:true});
    }
    const all=[...data.asked,...data.boards].filter(i=>!i.later&&!i.resolved);
    count(Object.fromEntries(Object.keys(projects).map(s=>[s,all.filter(i=>i.space===s).length])));
    draw();
  }
  async function finish(){
    sending=false;marks();
    if(!body.isConnected)return;
    if(body.contains(document.activeElement))document.activeElement.blur?.();
    await refresh();
  }
  async function send(cards){
    if(sending||!cards.length)return;
    sending=true;marks();
    // The last spoken words belong to the answer.
    if(voice?.current()&&!await voice.stop()){sending=false;marks();return;}
    try{
      const fields=cards.map(fieldOf);
      for(const field of fields)await field?.ready();
      // A poll can reopen a question while focus keeps its old card on screen.
      const answers=cards.map(({dataset:{key},revision,draft},n)=>{
        const {choice,words}=draft,of=entryOf(key),field=fields[n];
        return {[of===key?"key":"id"]:of,revision,choice,words:field?.words()??words,said:field?.said()};
      });
      const begun=performance.now(),{saved,refused}=await post("host",{answers},"decide");
      const not=new Set(refused.map(r=>String(r.key??r.id)));
      const accepted=cards.filter(node=>!not.has(node.dataset.key));
      for(const node of accepted)dropSent(node);
      const left=data.hold-Math.ceil((performance.now()-begun)/1000);
      const warning=refused.length?tr`Unsent items: ${refused.length}. Check the pending list.`+(refused.some(r=>drafts.get(String(r.key??r.id))?.words.trim())?" "+tr`What you wrote is still here, at the top.`:""):"";
      const notice=sent=>[sent,warning].filter(Boolean).join(" · ");
      if(saved.length&&left>0){
        const sent=answers.filter((_,i)=>!not.has(cards[i].dataset.key));
        toast(notice(tr`${saved.length} sent. You can undo ${many(saved.length,"it","them")} for ${left} ${many(left,"second","seconds")}.`),()=>takeBack(saved,sent,accepted.map(node=>node.about)),undefined,left*1000);
      }else toast(saved.length?notice(tr`Sent`+" · "+saved.length):warning);
    }catch(err){toast(err.away?tr`No reply, so it is unclear whether it arrived. Just send again. It will not arrive twice.`:err.message);}
    await finish();
  }
  async function takeBack(ids,sent,about){
    const old=[];
    let lost="";
    // Undo can cover 40 answers. Another device can fill the recent list once these enter the queue.
    // The server returns the saved ids in submission order.
    for(const [n,id] of ids.entries()){
      const {key,words,said,choice,revision}=sent[n];
      try{await takeOne({...about[n],id,revision,board:key,words,said,selected:choice});old.push(id);}catch(err){lost=err.message;}
    }
    toast(!lost?old.length>1?tr`${old.length} undone. They are back at the top.`:tr`Undone. It is back at the top.`:old.length?tr`Undo confirmed for some answers only. Check the rest in “Decisions”.`:lost);
    body.querySelector("textarea:focus")?.blur();
    await refresh();
  }
  const change=(node,fields)=>{
    const key=node.dataset.key;
    // A translation may finish on a card that was left behind.
    const save=node.isConnected||sameDraft(drafts.get(key),node.draft);
    node.draft={choice:null,words:"",...node.draft,...fields,about:node.about,tongue:fieldOf(node).kept};
    if("choice" in fields||"words" in fields){
      if(node.draft.reviewed)node.querySelector(".dc-hint").textContent="";
      delete node.draft.reviewed;
      node.draft.editedAtRevision=node.revision??0;
    }
    if(save)keep(key,node.draft);
    marks();
  };
  const entryOf=key=>key.length===64?key:Number(key);
  const fieldOf=node=>prompts.tongueOf(node.querySelector("textarea"));
  async function tell(node,fields,said){
    const key=node.dataset.key;
    if(sending)return;
    sending=true;marks();
    if(voice?.current()&&!await voice.stop()){sending=false;marks();return;}
    try{
      if("question" in fields){
        const field=fieldOf(node);
        await field?.ready();
        fields={...fields,question:field?.words()??node.draft?.words??"",said:field?.said()};
      }
      await post("host",{entry:entryOf(key),...fields},"decide");
      // The words were a question, so they and the choice beside them are no answer any more.
      if("question" in fields)dropSent(node);
      toast(said);
    }catch(err){toast(err.message);}
    await finish();
  }
  async function fileQuestion(key,mark,revision){
    if(sending)return;
    if(mark&&!confirm(tr`Mark as resolved? The original chat will check. This sends no answer and grants no permission. You can reopen it, and the controller can ask again if needed.`))return;
    sending=true;marks();
    if(voice?.current()&&!await voice.stop()){sending=false;marks();return;}
    try{
      const result=await post("host",{entry:entryOf(key),resolved:mark,revision},"decide");
      if(mark){
        const draft=drafts.get(key);
        if(draft)keep(key,{...draft,reviewed:true});
        toast(tr`Moved to Resolved. No answer sent.`,()=>fileQuestion(key,false,result.revision));
      }else toast(tr`Reopened for your decision.`);
    }catch(err){toast(err.message);}
    await finish();
  }
  async function copy(button){
    const code=button.closest("[data-gone]")?.querySelector(".dc-own")||button.previousElementSibling;
    try{await navigator.clipboard.writeText(code.textContent);button.textContent=tr`Copied`;}
    catch{getSelection().selectAllChildren(code);button.textContent=tr`Copy failed. Original kept. Copy it manually.`;}
    setTimeout(()=>{button.textContent=tr`Copy`;},2500);
  }
  body.addEventListener("click",e=>{
    if(e.target.closest("[data-copy]"))return copy(e.target.closest("[data-copy]"));
    const gone=e.target.closest("[data-gone]");
    if(gone&&e.target.closest("[data-drop],[data-tell]")){
      const key=gone.dataset.gone,draft=drafts.get(key),{seat,question}=draft?.about||{};
      if(!draft)return;
      // Nobody may guess the chat: the answer can be one that only Claude may read.
      if(e.target.closest("[data-tell]")){
        if(!seat)return;
        if(!canTell(seat))return toast(tr`There is no such open workspace. Nothing loaded. Check the workspace list.`);
        if(!tellChat(seat,(question?tr`About “${question}”: `:"")+draft.words,ownOf(draft)&&draft.tongue.pairs))return toast(tr`Chat box full. Text not inserted. Shorten the text.`);
        return drop(key);
      }
      drop(key);body.querySelector("textarea:focus")?.blur();draw();
      return toast(tr`Discarded.`,()=>{keep(key,draft);if(body.isConnected){body.querySelector("textarea:focus")?.blur();draw();}});
    }
    const node=e.target.closest("[data-key]"),pick=e.target.closest("[data-choice]");
    const restore=e.target.closest(".dc-reopen");
    if(restore)return fileQuestion(restore.closest("[data-review]").dataset.review,false,Number(restore.dataset.revision));
    if(e.target.closest(".dc-resolve"))return fileQuestion(node.dataset.key,true,node.revision??0);
    const mic=e.target.closest(".dc-mic");
    if(mic)speak(node.querySelector("textarea"),mic,words=>{node.querySelector(".dc-hint").textContent=words;},node.dataset.seat);
    else if(pick)change(node,{choice:pick.getAttribute("aria-pressed")==="true"?null:Number(pick.dataset.choice)});
    else if(e.target.closest(".dc-send"))send([node]);
    else if(e.target.closest(".dc-back"))tell(node,{question:""},tr`Sent to the controller. This stays open, and the explanation will be added here.`);
    else if(e.target.closest(".dc-put")){
      const put=!node.closest(".dc-later");
      tell(node,{later:put},put?tr`Moved down. Nothing was answered for you.`:tr`Moved back up.`);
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
    try{await takeOne(item);toast(item.state==="chat"?tr`Moved back up. The controller will be told.`:tr`Undone. It is back at the top.`);}
    catch(err){button.disabled=false;toast(err.message);}
    body.querySelector("textarea:focus")?.blur();
    await refresh();
  });
  const requests=()=>{
    const n=native();
    permits.hidden=!n;
    permits.textContent=tr`${n} permission ${many(n,"request","requests")} to handle separately →`;
  };
  permits.onclick=openNative;
  requests();
  await others;
  for(const [place,draft] of all("decide/"))if(!reopening.has(place.slice(7)))drafts.set(place.slice(7),draft);
  await load();
  if(visit!==visits)return;
  // Decide on a task leads to one question. The page is on screen by the next frame.
  const wanted=entry&&body.querySelector(".dc-wanted");
  if(wanted){
    if(wanted.matches("[data-key]"))wanted.querySelector(".dc-detail").open=true;
    if(done.contains(wanted))done.open=true;
    const history=wanted.closest(".dc-history");
    if(history)history.open=true;
    resolved.open=resolved.contains(wanted);later.open=later.contains(wanted);
    requestAnimationFrame(()=>wanted.scrollIntoView({block:"start"}));
  }
  else if(entry)toast(tr`Already answered or withdrawn by the controller. No further answer needed.`);
  // The phone may freeze the timer for hours. Catch up once on return.
  let beat=0,hiddenAt=0;
  const end=new AbortController(),period=6;
  const poll=()=>{
    requests();
    if(!document.hidden&&!sending)refresh();
  };
  document.addEventListener("visibilitychange",()=>{
    if(document.hidden){hiddenAt=serverNow();return;}
    if(!hiddenAt||serverNow()-hiddenAt<period*1000||visit!==visits||!body.isConnected)return;
    hiddenAt=beat=0;
    poll();
  },{signal:end.signal});
  const timer=setInterval(()=>{
    if(!body.isConnected){
      end.abort();
      // Leaving the page ends the recording. What was said stays in the draft.
      if(voice?.current()&&body.contains(voice.mic))voice.stop();
      return clearInterval(timer);
    }
    if(++beat%period===0)poll();
  },1000);
}
