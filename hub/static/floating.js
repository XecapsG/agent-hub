// One chat in a small window over the other pages, so the owner can read and talk at the same time.
// The window holds the chat of chat.js itself. It moves between the page and the window and is never copied.
import {phrases,tr} from "./lang.js";
import {targets} from "./targets.js";
import {startHelper} from "./helper.js";
import {controllerStatus,linkFor} from "./rules.js";
import {esc,opt} from "./ui.js";
import {high} from "./phone.js";
import * as shown from "./shown.js";
import {meets,rect,within} from "./spring.js";

const KEY=document.documentElement.dataset.hub+"-floating",GAP=10,WIDTH=300,HEIGHT=250;
// These dialogs only show pictures. The window goes along on top of them, or they would cover and lock it.
const VIEWERS="dialog:is(.picture-viewer,#viewer,.media-preview)[open]";
// Bars at the lower edge of a page. The window and its helper stay above them.
const BARS="#view :is(#dock,.composer,.duty,.picture-draft,.dc-bar),#recording";
const svg=path=>`<svg class="i" viewBox="0 0 24 24" aria-hidden="true"><path d="${path}"/></svg>`;
// Drawn like the icons of ultra.js.
export const closePath="M6.5 6.5l11 11M17.5 6.5l-11 11";
const marks={small:"M6 4.5h12A2.5 2.5 0 0 1 20.5 7v10a2.5 2.5 0 0 1-2.5 2.5H6A2.5 2.5 0 0 1 3.5 17V7A2.5 2.5 0 0 1 6 4.5zM12.5 12H17v4h-4.5z",line:"M6 12h12",open:"m6 14.5 6-6 6 6",
  full:"M4.5 9.5v-3a2 2 0 0 1 2-2h3m5 0h3a2 2 0 0 1 2 2v3m0 5v3a2 2 0 0 1-2 2h-3m-5 0h-3a2 2 0 0 1-2-2v-3",shut:closePath};
const find=id=>targets.find(t=>t.id===id);
const nameOf=t=>t.parent?shown.called(t):t.name,name=id=>nameOf(find(id));

// A button that puts a reference into the draft of one chat. The words of the owner follow it.
export const sayThis=(to,line,label=tr`Discuss`)=>find(to)?`<button type="button" class="soft say-this" data-to="${esc(to)}" data-say="${esc(line)}" title="${tr`Puts it into the mini chat’s draft, so you can go on from there`}"><svg class="i" viewBox="0 0 24 24" aria-hidden="true"><path d="M5.5 5.5h13A2.5 2.5 0 0 1 21 8v6.5a2.5 2.5 0 0 1-2.5 2.5H12l-4.5 3.5V17h-2A2.5 2.5 0 0 1 3 14.5V8a2.5 2.5 0 0 1 2.5-2.5zM8 11.2h.01M12 11.2h.01M16 11.2h.01"/></svg>${label}</button>`:"";
// A draft that only names what it is about, with nothing said yet. The page puts such a line in, see sayThis.
export const onlyNames=text=>text.split("\n").every(line=>phrases.named.test(line.trim()));

function read(store,base){
  try{
    const saved=JSON.parse(store().getItem(KEY));
    for(const key of Object.keys(base))if(typeof saved?.[key]===typeof base[key])base[key]=saved[key];
  }catch{/* Private window or a damaged value: start from the default. */}
  return base;
}

export function startFloating({prepare,portrait,wears,quote,go,toast}){
  const view=document.querySelector("#view"),header=document.querySelector("body>header");
  const narrow=matchMedia("(max-width:730px)");
  // x and y are shares of the free room, so the window keeps its corner on every screen.
  // Whether it is open belongs to this tab and survives a reload.
  const spot=read(()=>localStorage,{x:1,y:1,w:440,h:620,target:"",space:""});
  const live=read(()=>sessionStorage,{open:false,line:false,back:"briefing"});
  // Another tab can change the shared default while this chat is open.
  if(live.open)Object.assign(spot,read(()=>sessionStorage,{target:spot.target,space:spot.space}));
  if(!find(spot.target))live.open=false;
  // The target whose chat fills the page, the workspace of the page, and the chat that was last in the window.
  // turned is another chat she stands for on such a page, until the page changes.
  let showing="",turned="",space="host",root=null,held="",reading=0,drag=null,slid=false,due=0,drawn=0,newest=0;
  const fresh=new Set(),was={};

  const box=document.createElement("section");
  box.id="floating";box.hidden=true;box.setAttribute("aria-label",tr`Mini chat`);
  const act=(id,label)=>`<button type="button" class="icon" data-act="${id}" aria-label="${label}" title="${label}">${svg(marks[id])}</button>`;
  box.innerHTML=`<div class="fl-bar"><span class="fl-face"></span><select aria-label="${tr`Who to talk to`}">${targets.map(t=>opt(t.id,name(t.id))).join("")}</select>
      <small class="fl-state" role="status"></small>${act("line",tr`Shrink to one line`)}${act("open",tr`Open the mini chat`)}${act("full",tr`Open the full chat`)}${act("shut",tr`Close the mini chat`)}</div>
    <button type="button" class="fl-last" title="${tr`Open the mini chat`}"><span></span></button><div class="fl-chat"></div>
    ${["n","e","s","w","ne","se","sw","nw"].map(e=>`<i data-edge="${e}"></i>`).join("")}`;
  const helper=startHelper({targets,name,portrait,wears,pick:choose,turn,
    quiet:()=>!talking()&&document.querySelector("#recording").hidden&&!view.querySelector("[aria-pressed=true]:is(#mic,.dc-mic)"),
    tap:()=>box.hidden?choose(next()):shut(),
    resized:()=>fit(),switched:()=>place(),taken:()=>stay(),dropped(){fit(true);helper.rest();}});
  document.body.append(helper.root,box);
  document.addEventListener("joined",({detail:t})=>{box.querySelector("select").insertAdjacentHTML("beforeend",opt(t.id,nameOf(t)));});
  // The owner took a chat out of the list. Its window closes, and she no longer stands for it.
  document.addEventListener("left",({detail:id})=>{
    box.querySelector(`option[value="${id}"]`)?.remove();
    fresh.delete(id);
    if(showing===id)showing="";
    if(turned===id)turned="";
    if(spot.target===id){spot.target="";live.open=false;box.hidden=true;keep();}
    if(held===id){held="";root=null;chat.replaceChildren();}
    paint();place();
  });
  document.addEventListener("translated",()=>{
    for(const one of box.querySelector("select").options)one.textContent=name(one.value);
    paint();
  });
  const chat=box.querySelector(".fl-chat"),select=box.querySelector("select"),state=box.querySelector(".fl-state");
  const face=box.querySelector(".fl-face"),last=box.querySelector(".fl-last"),line=last.firstElementChild;
  const part=selector=>root.querySelector(selector);
  const talking=()=>!box.hidden&&part("#mic").getAttribute("aria-pressed")==="true";
  const seen=id=>id===showing||!box.hidden&&id===spot.target;
  const next=()=>turned||showing||(spot.space===space&&find(spot.target)?spot.target:space);

  function keep(change){
    try{sessionStorage.setItem(KEY,JSON.stringify({...live,target:spot.target,space:spot.space}));}
    catch{/* The open chat lasts until this page closes. */}
    // Navigation belongs to this tab. Only a deliberate switch or drag changes the shared defaults.
    if(!change)return;
    const shared=read(()=>localStorage,{...spot});
    try{localStorage.setItem(KEY,JSON.stringify({...shared,...change}));}
    catch{/* Private window: this page still remembers. */}
  }
  const share=(n,free)=>free>0?within(n/free,0,1):1;
  const seenAt=(place,list)=>[...place.querySelectorAll(list)].map(node=>node.getBoundingClientRect()).filter(r=>r.height&&r.width);
  // The free room between the top bar and whatever bar the page or the open picture has under this part of the window.
  function measureBars(){
    // The header already fits between the safe edges set by phone.css. A fixed window ignores body padding.
    const bar=header.getBoundingClientRect(),top=bar.bottom+GAP,host=box.parentElement;
    const left=(bar.left||0)+GAP,width=(bar.width||innerWidth)-2*GAP;
    const bars=host===document.body?seenAt(document,BARS):seenAt(host,".picture-steps");
    const all=high(),near=bars.filter(b=>b.bottom>all-100);
    return (l=0,r=innerWidth)=>{
      const low=Math.min(all,...near.filter(b=>b.left<r&&b.right>l).map(b=>b.top))-GAP;
      return {left,top,width,height:low-top,low};
    };
  }
  const room=(l,r)=>measureBars()(l,r);
  // What she must not cover: the buttons of the top bar, the fields with their microphones, and the row that sends a decision.
  // Then everything else on the page that can be pressed. Of a long row or a large picture enough stays free beside her, so
  // she only goes a short way for one, and a longer one for a line of text. Whatever is scrolled out of its box or lies
  // below the window does not count.
  function kept(){
    const walls=seenAt(document,"body>header :is(button,a),#view .dc-acts,#view .dc-reopen,"+BARS).map(({left:l,top:t,right:r,bottom:b})=>({l,t,r,b,weight:1e9}));
    const boxes=new Map(),over=!box.hidden&&box.getBoundingClientRect();
    for(const node of document.querySelectorAll("main :is(button,a[href],input,select,textarea,summary),#toast button")){
      if(shown.folded?.(node))continue;
      let {left:l,top:t,right:r,bottom:b,width,height}=node.getBoundingClientRect();
      if(!width||!height||b<0||t>innerHeight||node.disabled||!(node.checkVisibility?.({visibilityProperty:true})??true))continue;
      const frame=node.closest(".workspace,.dialogue,#flow,#list");
      if(frame){
        if(!boxes.has(frame))boxes.set(frame,frame.getBoundingClientRect());
        const f=boxes.get(frame);
        l=Math.max(l,f.left);r=Math.min(r,f.right);t=Math.max(t,f.top);b=Math.min(b,f.bottom);
        if(r-l<2||b-t<2)continue;
      }
      if(over&&l>=over.left&&r<=over.right&&t>=over.top&&b<=over.bottom)continue;
      walls.push({l,t,r,b,weight:width<=260||node.matches("input,textarea,select")?1e8:height<80?2.5e5:1e5});
    }
    return walls;
  }
  // Of the window, its bar and its field count as much. The text between them only gives way if nothing else is free.
  function pane({l,t,r,b},field=live.line?0:part(".composer").offsetHeight+18){
    return [{l,t,r,b,weight:1e7},{l,t,r,b:live.line?b:t+50,weight:1e9},{l,t:b-field,r,b,weight:1e9}];
  }
  // The window may stand aside for her. When she is taken away, it stays where the owner sees it.
  function stay(){
    if(box.hidden||narrow.matches)return;
    const {left:x,top:y,width:w,height:h}=box.getBoundingClientRect(),area=room(x,x+w);
    Object.assign(spot,{x:share(x-area.left,area.width-w),y:share(y-area.top,area.height-h)});
    keep({x:spot.x,y:spot.y});
  }
  // Without an argument the window makes room for the helper if it can. With push she gives way to the window, and
  // the answer is whether she had to.
  function fit(push){
    // Her size may change in the middle of a drag, which asks for another look as well.
    push||=!!drag?.on;
    const walls=helper.root.hidden?[]:kept();
    if(box.hidden){helper.place(walls,push);return false;}
    const log=part(".dialogue"),end=log.scrollHeight-log.scrollTop-log.clientHeight<40;
    const field=live.line||narrow.matches?0:part(".composer").offsetHeight+18;
    const areaOf=narrow.matches?null:measureBars();
    const lineH=live.line&&!narrow.matches?(box.style.height==="auto"?box.offsetHeight:(box.style.height="auto",box.offsetHeight)):0;
    const her=helper.place(walls,push);
    let gone=false;
    if(narrow.matches)box.removeAttribute("style");
    else{
      const {left,width}=areaOf(),w=within(spot.w,Math.min(WIDTH,width),width);
      const at=x=>{
        const area=areaOf(x,x+w);
        const h=live.line?lineH:Math.round(within(spot.h,Math.min(HEIGHT,area.height),area.height));
        return rect(x,area.top+within(spot.y,0,1)*Math.max(0,area.height-h),w,h);
      };
      let own=at(left+within(spot.x,0,1)*(width-w));
      if(her&&meets(own,her,GAP/2)){
        // She steps aside, unless the window would push her away from her place.
        gone=helper.place([...walls,...pane(own,field)],push).off>2;
        const sides=[her.l-GAP-w,her.r+GAP].filter(x=>x>=left&&x+w<=left+width).sort((a,b)=>Math.abs(a-own.l)-Math.abs(b-own.l));
        if(gone&&!push&&sides.length){
          gone=false;own=at(sides[0]);
          helper.place([...walls,...pane(own,field)]);
        }
      }
      const css={width:Math.round(w)+"px",height:live.line?"auto":Math.round(own.b-own.t)+"px",top:Math.round(own.t)+"px",left:Math.round(own.l)+"px"};
      for(const [k,v] of Object.entries(css))if(box.style[k]!==v)box.style[k]=v;
    }
    if(end)log.scrollTop=log.scrollHeight;
    return gone;
  }
  function settle(){
    const host=!box.hidden&&[...document.querySelectorAll(VIEWERS)].at(-1)||document.body;
    document.body.classList.toggle("float-open",host===document.body&&!box.hidden&&!live.line);
    if(box.parentElement===host)return;
    const at=reading;
    host.append(box);
    if(!box.hidden)part(".dialogue").scrollTop=at;
    redrawn.disconnect();
    if(host!==document.body)redrawn.observe(host,{childList:true});
    fit();
  }
  // One viewer writes its whole content again for every view.
  const redrawn=new MutationObserver(settle);
  new MutationObserver(settle).observe(document.body,{subtree:true,attributes:true,attributeFilter:["open"]});

  function place(){
    const on=live.open&&spot.target!==showing;
    box.hidden=!on;
    // A phone gives half its height to the window. The rest belongs to the page.
    helper.show((!showing||helper.inChats())&&!(on&&(helper.plain()||narrow.matches)));
    box.classList.toggle("line",live.line);
    if(!on)chat.replaceChildren();
    else if(held!==spot.target||!chat.firstChild){
      held=spot.target;
      root=prepare(held);
      chat.replaceChildren(root);
      box.dataset.space=find(held).parent||held;
      newest=0;
      changed.disconnect();
      changed.observe(root,{subtree:true,childList:true,characterData:true,attributes:true,attributeFilter:["aria-pressed","disabled"]});
    }
    settle();fit();paint();
  }
  const later=()=>{due||=setTimeout(()=>{due=0;paint();},120);};
  const changed=new MutationObserver(later);

  // One line: the words being spoken, a message of the chat, the unsent draft, or the end of the answer.
  function ending(on){
    const draft=part(".composer textarea").value.trim(),hint=part(".chat-info").textContent;
    if(on&&draft)return [draft,true];
    if(hint)return [hint];
    if(draft)return [tr`Not sent yet: ${draft}`];
    const now=root.querySelector(".piece[data-state=busy] .piece-now");
    if(now)shown.preview(now);
    if(now)return [tr`Busy`+" · "+now.textContent,false,now.parentElement?.querySelector("[data-turn]")];
    const body=[...root.querySelectorAll(".bubble.agent>div")].at(-1);
    if(body)shown.preview(body);
    const block=body&&([...body.querySelectorAll("p,li,tr,h3,h4,pre")].at(-1)||body);
    return [block?.textContent.trim().split("\n").at(-1)||name(held),false,body?.parentElement?.querySelector("[data-turn]")];
  }
  // Only mirror the switch already attached to an AI answer or progress note. Drafts and status hints have none.
  let compactSwitch=null;
  function paint(){
    if(compactSwitch&&(box.hidden||!live.line)){compactSwitch.remove();compactSwitch=null;}
    if(!box.hidden){
      const on=talking(),{state:now}=controllerStatus(held);
      select.value=held;select.disabled=on;select.title=on?tr`Recording. You can switch once it ends`:tr`Talk to someone else`;
      // A session of a project may be away although the page itself is connected.
      const guest=linkFor(held);
      state.textContent=guest?guest.word:{idle:tr`Connected`,active:tr`Busy`,offline:tr`Offline`}[now]||"";
      state.dataset.state=guest&&!guest.there?"offline":now;
      if(face.dataset.html!==portrait(held))face.innerHTML=face.dataset.html=portrait(held);
      if(live.line){
        const [text,tail,button]=ending(on);
        line.textContent=text;last.classList.toggle("tail",!!tail);
        if(button?.dataset.turn!==compactSwitch?.dataset.turn){
          compactSwitch?.remove();
          compactSwitch=button?.cloneNode(true);
          if(compactSwitch)last.after(compactSwitch);
        }
      }
    }
    if(root&&controllerStatus(held).answerId===undefined){
      // Answers carry the time they were written, so reading them again after a reconnect is not news.
      const at=Math.max(0,...[...root.querySelectorAll(".bubble.agent")].slice(-6).map(b=>Number(b.dataset.stamp)||0));
      if(at>newest&&newest&&!seen(held))fresh.add(held);
      newest=Math.max(newest,at);
    }
    for(const id of fresh)if(seen(id))fresh.delete(id);
    const id=box.hidden?next():held;
    helper.paint({id,open:!box.hidden,here:box.hidden&&!!showing,same:id===showing,fresh});
  }

  function open(target,small=false){
    if(!find(target))return;
    Object.assign(spot,{target,space});
    Object.assign(live,{open:true,line:small});
    keep({target,space});place();
  }
  function shut(){
    live.open=false;turned="";
    keep();place();
    if(!helper.root.hidden)helper.root.querySelector("#floatingOpen").focus({focusVisible:false});
  }
  // Put the cursor behind the draft. Words that are being spoken stay with the chat that hears them.
  function talk(target){
    if(!find(target))return;
    if(target!==showing){
      if(talking()&&held!==target){toast(tr`Recording for ${name(held)}. The reference is in your draft to ${name(target)}. Switch once you finish recording.`);return;}
      open(target,live.line&&talking());
    }
    const text=(target===showing?prepare(target):root).querySelector(".composer textarea");
    text.focus();
    text.setSelectionRange(text.value.length,text.value.length);
  }
  function shrink(){
    if(talking()&&held!==showing){toast(tr`The mini chat is recording for ${name(held)}. Please finish that first.`);return;}
    Object.assign(spot,{target:showing,space});
    Object.assign(live,{open:true,line:false});
    keep({target:showing,space});go(live.back);
  }

  function choose(target){
    if(talking()&&held!==target){toast(tr`Recording for ${name(held)}. Please finish that before you switch.`);return;}
    if(target===showing){
      // This chat fills the page already.
      if(!box.hidden)shut();
      return talk(target);
    }
    open(target,live.line&&!box.hidden);
    // On a phone the keyboard would cover the page.
    if(!narrow.matches)part(".composer textarea").focus();
  }
  // The next chat in turn. An open window shows it at once, and waits aside while its chat fills the page.
  function turn(target){
    if(talking()&&held!==target){toast(tr`Recording for ${name(held)}. Please finish that before you switch.`);return;}
    turned=showing&&target!==showing?target:"";
    if(live.open||!showing)Object.assign(spot,{target,space});
    keep(live.open||!showing?{target,space}:null);
    if(live.open)place();else paint();
  }
  select.onchange=()=>choose(select.value);
  // The end of a drag is not a click.
  last.onclick=e=>{if(!slid||!e.detail)open(held);};
  box.addEventListener("click",e=>{
    const what=e.target.closest("[data-act]")?.dataset.act;
    if(what==="shut")shut();
    else if(what==="full"){box.parentElement.close?.();go("chat/"+held);}
    else if(what)open(held,what==="line");
    // The viewer around the window must not take clicks and arrow keys that belong to the chat.
    if(box.parentElement!==document.body)e.stopPropagation();
  });
  box.addEventListener("keydown",e=>{
    if(e.key==="Escape"&&!e.isComposing&&box.parentElement===document.body&&!talking()){e.stopPropagation();shut();}
    if(box.parentElement!==document.body)e.stopPropagation();
  });
  // Dictation reports its words with events that do not bubble.
  box.addEventListener("input",later,true);
  // An answer on the decision page has a microphone of its own. Only one of the two may listen.
  box.addEventListener("click",e=>{
    if(!e.target.closest("#mic")||talking()||!view.querySelector(".dc-mic[aria-pressed=true]"))return;
    e.stopPropagation();toast(tr`Recording for a decision. Please finish that first.`);
  },true);
  box.addEventListener("scroll",e=>{if(e.target===root?.querySelector(".dialogue"))reading=e.target.scrollTop;},true);
  document.addEventListener("click",e=>{
    const button=e.target.closest("[data-say]");
    if(!button)return;
    if(!find(button.dataset.to))return toast(tr`There is no such open workspace. Nothing loaded. Check the workspace list.`);
    if(!quote(button.dataset.to,button.dataset.say,true))toast(tr`Draft too long or being sent. Nothing inserted. Check the draft in the small window.`);
  });
  document.querySelector("#recording a").addEventListener("click",e=>{
    if(showing)return;
    e.preventDefault();open(e.currentTarget.hash.split("/")[1]||"host");
  });
  document.addEventListener("workstatus",()=>{
    for(const {id} of targets){
      const {state:now,answerId}=controllerStatus(id);
      if(!["idle","active"].includes(now))continue;
      // Only older streams need the change from busy to idle as a signal.
      const answered=answerId===undefined?was[id]==="active"&&now==="idle"&&linkFor(id)?.there!==false:
        typeof was[id]==="number"&&answerId>was[id];
      if(answered){
        helper.done(id);
        if(!seen(id))fresh.add(id);
      }
      was[id]=answerId??now;
    }
    later();
  });

  box.addEventListener("pointerdown",e=>{
    const edge=e.target.dataset.edge,on=e.target.closest(".fl-bar,.fl-last");
    if(!e.isPrimary||e.button||narrow.matches||!edge&&(!on||e.target.closest(".fl-bar :is(button,select)")))return;
    const r=box.getBoundingClientRect();
    slid=false;
    drag={edge:edge||"",id:e.pointerId,x:e.clientX,y:e.clientY,from:{x:r.left,y:r.top,w:r.width,h:r.height},on:false};
    // A press on the one line may still become a click.
    if(!e.target.closest(".fl-last")){e.preventDefault();box.setPointerCapture(e.pointerId);}
  });
  box.addEventListener("pointermove",e=>{
    if(e.pointerId!==drag?.id)return;
    // The button was released outside of the window, where nobody heard it.
    if(e.pointerType==="mouse"&&!e.buttons)return release();
    const dx=e.clientX-drag.x,dy=e.clientY-drag.y,{edge,from}=drag;
    if(!drag.on){
      if(Math.hypot(dx,dy)<4)return;
      drag.on=true;
      box.setPointerCapture(e.pointerId);
    }
    let area=room(),{x,y,w,h}=from;
    if(!edge){x=within(x+dx,area.left,area.left+area.width-w);y+=dy;}
    if(edge.includes("e"))w=within(w+dx,WIDTH,area.left+area.width-x);
    if(edge.includes("w")){w=within(w-dx,WIDTH,x+w-area.left);x=from.x+from.w-w;}
    // The lower limit depends on what lies below the window here.
    area=room(x,x+w);
    if(edge.includes("s"))h=within(h+dy,HEIGHT,area.low-y);
    if(edge.includes("n")){h=within(h-dy,HEIGHT,y+h-area.top);y=from.y+from.h-h;}
    if(edge)Object.assign(spot,{w},live.line?{}:{h});
    Object.assign(spot,{x:share(x-area.left,area.width-w),y:share(y-area.top,area.height-h)});
    drag.pushed=fit(true);
  });
  // The same as with her: selected text of the page must not be dragged in place of the window.
  box.addEventListener("dragstart",e=>{if(drag)e.preventDefault();});
  function release(){
    slid=drag.on;
    if(slid){
      const {x,y,w,h}=spot;
      keep(drag.edge?{x,y,w,h}:{x,y});
    }
    if(drag.pushed)helper.rest();
    drag=null;
  }
  for(const kind of ["pointerup","pointercancel"])box.addEventListener(kind,e=>{if(e.pointerId===drag?.id)release();});

  const sizes=new ResizeObserver(()=>fit()),observed=new Set(),rec=document.querySelector("#recording");
  sizes.observe(view);
  if(rec)sizes.observe(rec);
  // The page writes its own content. Follow its bars, and offer the small window in the header of a chat.
  function follow(){
    drawn=0;
    const now=new Set(document.querySelectorAll(BARS));
    now.delete(rec);
    for(const bar of observed)if(!now.has(bar)){sizes.unobserve(bar);observed.delete(bar);}
    for(const bar of now)if(!observed.has(bar)){sizes.observe(bar);observed.add(bar);}
    const more=document.querySelector("#topic #more");
    if(showing&&more&&!document.querySelector("#toFloating")){
      more.insertAdjacentHTML("beforebegin",`<button type="button" class="soft" id="toFloating" title="${tr`Turn into a mini chat, so you can talk while you look at other pages`}">${svg(marks.small)}<span>${tr`Mini chat`}</span></button>`);
      document.querySelector("#toFloating").onclick=shrink;
    }
    fit();
  }
  const hasElement=list=>[...list].some(node=>node.nodeType===1);
  new MutationObserver(records=>{
    if(drawn||!records.some(r=>(hasElement(r.addedNodes)||hasElement(r.removedNodes))&&!r.target.closest?.(".composer")))return;
    drawn=requestAnimationFrame(follow);
  }).observe(view,{childList:true,subtree:true});
  // Words get wider when their font arrives. A row of buttons may then take a second line and move all below it.
  document.fonts?.addEventListener?.("loadingdone",()=>fit());
  for(const kind of ["resize","room"])addEventListener(kind,()=>fit());
  // What can be pressed moves with the page. She looks once it rests.
  let rolled=0;
  addEventListener("scroll",()=>{
    clearTimeout(rolled);
    rolled=setTimeout(fit,140);
  },{capture:true,passive:true});
  narrow.addEventListener("change",place);

  return {talk,settings:helper.settings,fresh:id=>fresh.has(id),head:helper.head,
    // Called on every page change, before the new page is drawn. A full page of the same chat takes the chat over.
    page(path,workspace){
      const [key,a,only]=path.split("/");
      turned="";
      showing=key==="chat"?a:"";
      space=key==="briefing"&&find(only)?.kind==="controller"?only:workspace;
      if(!showing)live.back=path;
      keep();place();
    }};
}
