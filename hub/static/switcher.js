// Which workspace is open, and the way to the others: one capsule in the top bar, beside it the faces of those used last, and under it
// a panel with all of them. The bar is as wide with twelve workspaces as with three. switcher.css draws it.
import {serverNow} from "./clock.js";
import {many,tr} from "./lang.js";
import {age,esc} from "./ui.js";

const MANY=7;
export const plusPath="M12 5v14M5 12h14";
const svg=path=>`<svg class="i" viewBox="0 0 24 24" aria-hidden="true"><path d="${path}"/></svg>`;
const opening={submitted:tr`Submitted`,opening:tr`Being set up`,failed:tr`Failed`};

// The others beside the open one. A click on a face puts the workspace that was open into its place, so nothing else moves and a second
// click on the same spot leads back. Only a workspace that had no face there brings the latest to the front.
export function seats(faces,recent,now,before,room){
  const free=recent.filter(id=>id!==now),at=faces.indexOf(now);
  const kept=at>=0?faces.map((id,i)=>i===at?before:id):before&&before!==now?[]:faces;
  return [...new Set([...kept.filter(id=>free.includes(id)),...free])].slice(0,room);
}

// about(id) tells what the page knows: state and started of the controller, doing (its newest note), answered, asks, reports, fresh.
// face(node,id) draws its head into a node. queue() lists the projects that are being set up. go(id) opens a workspace.
export function startSwitcher({nav,spaces,titles,short,face,about,queue,go}){
  const KEY=document.documentElement.dataset.hub+"-spaces";
  const tiny=matchMedia("(max-width:350px),(pointer:coarse) and (max-width:380px)"),phone=matchMedia("(max-width:730px)"),slim=matchMedia("(max-width:1420px)"),fine=matchMedia("(pointer:fine)");
  let now="",active="",open=false,recent=[...spaces],faces=[],facesHidden=false;
  try{
    const kept=JSON.parse(localStorage.getItem(KEY));
    recent=[...new Set([...kept.recent,...spaces])].filter(id=>spaces.includes(id));
    faces=kept.faces.filter(id=>spaces.includes(id));
  }catch{/* Private window, first visit or a damaged value: the order of the table. */}

  nav.innerHTML=`<button type="button" id="switch" popovertarget="spaces" aria-haspopup="dialog" aria-expanded="false" aria-controls="spaces"><span class="sw-who"></span><b class="fade"></b>${svg("m6 9 6 6 6-6")}</button><div id="recent" role="group" aria-label="${tr`Recently used workspaces`}"></div>`;
  const panel=document.createElement("div");
  panel.id="spaces";panel.popover="auto";
  panel.setAttribute("role","dialog");panel.setAttribute("aria-label",tr`Switch workspace`);
  // With a field on top the focus stays there, without one it is on the list. Either way the arrows move the mark in the list.
  const field=spaces.length>MANY;
  const line=(id,n)=>`<div role="option" id="space-${esc(id)}" class="sw-row" data-go="chat/${esc(id)}" data-space="${esc(id)}"${n<9?` aria-keyshortcuts="Alt+${n+1}"`:""}><span class="sw-who"></span>
      <span class="sw-what"><b class="fade">${esc(titles[id])}</b><small class="fade"></small></span><span class="sw-news"></span>${n<9?`<kbd>Alt ${n+1}</kbd>`:""}</div>`;
  panel.innerHTML=`${field?`<label class="sw-find">${svg("M18 10a8 8 0 1 1-16 0 8 8 0 0 1 16 0m-2.3 5.7 6 6")}<input type="search" role="combobox" aria-expanded="true" aria-autocomplete="list" aria-controls="spaceList" placeholder="${tr`Search workspaces`}" aria-label="${tr`Search workspaces`}" autocomplete="off"></label>`:""}
    <div id="spaceList" role="listbox" aria-label="${tr`Workspaces`}" tabindex="${field?-1:0}">${spaces.map(line).join("")}</div>
    <p class="empty" hidden>${tr`Workspace name unknown. Nothing opened. Check the workspace list.`}</p>
    <button type="button" class="sw-row sw-add" data-new-project><span class="sw-who">${svg(plusPath)}</span><span class="sw-what"><b>${tr`New project`}</b><small class="fade"></small></span></button>`;
  document.body.append(panel);
  const capsule=nav.querySelector("#switch"),row=nav.querySelector("#recent"),list=panel.querySelector("#spaceList"),find=panel.querySelector("input");
  const add=panel.querySelector(".sw-add"),options=[...list.children],keeper=find||list;
  const shown=()=>options.filter(o=>!o.hidden);
  document.addEventListener("joined",({detail:t})=>{
    if(t.kind!=="controller")return;
    list.insertAdjacentHTML("beforeend",line(t.id,options.length));
    options.push(list.lastElementChild);recent.push(t.id);
  });
  // Only what changed is written again, so a press or a pointer on it is never lost.
  const put=(node,html)=>{if(node.written!==html)node.innerHTML=node.written=html;};
  const say=(node,name,text)=>{if(node.getAttribute(name)!==text)node.setAttribute(name,text);};

  function doing(status){
    const {state,started,answered}=status,last=answered?tr`answered ${age(answered)}`:answered===undefined?tr`Loading…`:tr`No answers yet`;
    if(state!=="active")return ({offline:tr`Offline`+" · ",unknown:tr`Status unknown`+" · "}[state]||"")+last;
    const {doing}=status,minutes=started?Math.floor((serverNow()/1000-started)/60):0;
    return doing?tr`Busy`+" · "+doing:minutes>0?`${tr`Busy`} · ${tr`for ${minutes<60?tr`${minutes} min`:tr`${Math.floor(minutes/60)} h`}`}`:tr`Busy`;
  }
  // Red is something to read, gold waits for the owner, the ring breathes while the controller works.
  function mark(node,{state,asks,reports,fresh}){
    node.toggleAttribute("data-new",!!reports||fresh);node.toggleAttribute("data-waits",!!asks);node.toggleAttribute("data-busy",state==="active");
    return [asks&&tr`${asks} ${many(asks,"needs","need")} your decision`,reports&&tr`${reports} new ${many(reports,"report","reports")}`,fresh&&tr`new answer`].filter(Boolean);
  }
  function paint(){
    if(!now)return;
    face(capsule.firstChild,now);
    put(capsule.children[1],`<span class="full">${esc(titles[now])}</span><span class="short">${esc(short[now]||titles[now])}</span>`);
    // News of a workspace without a face here would go unseen.
    const away=spaces.filter(id=>id!==now&&(facesHidden||!faces.includes(id))).map(about);
    const waits=away.some(a=>a.asks),fresh=away.some(a=>a.reports||a.fresh),more=waits?tr`, another workspace needs your decision`:fresh?tr`, something new in another workspace`:"";
    const alert=waits?"waits":fresh?"new":"";
    if(capsule.dataset.else!==alert)capsule.dataset.else=alert;
    say(capsule,"aria-label",tr`${titles[now]}, switch workspace${more}`);say(capsule,"title",titles[now]+" · "+tr`Switch workspace${more}`);
    faces.forEach((id,n)=>{
      let button=row.children[n];
      if(!button){
        button=row.appendChild(document.createElement("button"));button.innerHTML='<span class="sw-who"></span>';
        button.type="button";button.className="sw-face";
      }
      if(button.dataset.space!==id){button.dataset.go="chat/"+id;button.dataset.space=id;}
      face(button.firstChild,id);
      const status=about(id),words=[titles[id],...status.state==="active"?[tr`Busy`]:[],...mark(button,status)].join(" · ");
      say(button,"aria-label",words);say(button,"title",words+(spaces.indexOf(id)<9?tr` (Alt ${spaces.indexOf(id)+1})`:""));
    });
    while(row.children.length>faces.length)row.lastChild.remove();
    if(!open)return;
    for(const option of options){
      const id=option.dataset.space,status=about(id),{asks,reports,fresh}=status,line=doing(status),[who,what,news]=option.children;
      face(who,id);put(what.lastChild,esc(line));
      put(news,(asks?`<i class="sw-asks">${tr`${asks} to decide`}</i>`:"")+(reports?`<i class="sw-reports">${tr`${reports} new ${many(reports,"report","reports")}`}</i>`:fresh?('<i class="sw-reports">'+tr`New answer`+"</i>"):""));
      say(option,"aria-selected",String(id===now));
      say(option,"aria-label",[titles[id],line,...mark(option,status)].join(tr`, `));
    }
    const waiting=queue();
    put(add.children[1].lastChild,esc(waiting.map(p=>p.title+" "+opening[p.state]).join(tr`, `)||tr`Set up a new workspace`));
  }
  function point(id){
    active=id;
    for(const option of options)option.classList.toggle("on",option.dataset.space===id);
    const on=options.find(o=>o.dataset.space===id);
    if(on){keeper.setAttribute("aria-activedescendant",on.id);on.scrollIntoView({block:"nearest"});}
    else keeper.removeAttribute("aria-activedescendant");
  }
  function filter(){
    const words=find.value.trim().toLowerCase();
    for(const o of options)o.hidden=!!words&&![titles[o.dataset.space],short[o.dataset.space],o.dataset.space].join(" ").toLowerCase().includes(words);
    const left=shown();
    panel.querySelector(".empty").hidden=!!left.length;
    point((left.find(o=>o.dataset.space===active)||left[0])?.dataset.space||"");
  }
  function place(){
    const box=capsule.getBoundingClientRect();
    panel.style.setProperty("--x",Math.round(phone.matches?8:box.left)+"px");
    panel.style.setProperty("--y",Math.round(box.bottom+8)+"px");
  }
  const native=!!panel.showPopover;
  const shut=()=>{if(open)native?panel.hidePopover():toggle(false);};
  const showPanel=()=>native?panel.showPopover():toggle(true);
  // All is ready before the panel shows, so the first key already counts.
  function toggle(next){
    open=next;
    if(!native)panel.hidden=!open;
    say(capsule,"aria-expanded",String(open));
    if(!open)return;
    if(find)find.value="";
    for(const o of options)o.hidden=false;
    panel.querySelector(".empty").hidden=true;
    place();paint();point(now);
    // The browser puts the focus there. The keyboard of a phone would cover the list.
    for(const node of [keeper,list])node.autofocus=node===(fine.matches?keeper:list);
    if(!native)(fine.matches?keeper:list).focus({preventScroll:true});
  }
  if(native){
    panel.addEventListener("beforetoggle",e=>toggle(e.newState==="open"));
    panel.addEventListener("toggle",()=>{if(open)point(active);});
  }else{
    panel.hidden=true;
    panel.classList.add("sw-fallback");
    capsule.addEventListener("click",()=>toggle(!open));
    document.addEventListener("pointerdown",e=>{
      if(open&&!panel.contains(e.target)&&!capsule.contains(e.target))shut();
    },true);
  }
  // Whoever leaves with the Tab key is done here.
  panel.addEventListener("focusout",e=>{if(e.relatedTarget&&!panel.contains(e.relatedTarget)&&e.relatedTarget!==capsule)shut();});
  panel.addEventListener("click",e=>{if(e.target.closest("[data-go],[data-new-project]"))shut();});
  list.addEventListener("pointermove",e=>{const o=e.target.closest(".sw-row");if(o&&o.dataset.space!==active)point(o.dataset.space);});
  find?.addEventListener("input",filter);
  panel.addEventListener("keydown",e=>{
    if(e.isComposing)return;
    const rows=shown(),at=rows.findIndex(o=>o.dataset.space===active),onAdd=document.activeElement===add;
    const to={ArrowDown:at+1,ArrowUp:onAdd?rows.length-1:at-1,...find?{}:{Home:0,End:rows.length-1}}[e.key];
    if(e.key==="Escape"){
      // Nothing else on the page may close with it.
      e.stopPropagation();e.preventDefault();shut();capsule.focus();
    }else if(to!==undefined){
      e.preventDefault();
      if(onAdd&&e.key!=="ArrowUp")return;
      // New project is no workspace to choose, so it is a button below the list and takes the focus itself.
      if(to>=rows.length){point("");add.focus();}
      else if(rows.length){keeper.focus({preventScroll:true});point(rows[Math.max(0,to)].dataset.space);}
    }else if(!onAdd&&(e.key==="Enter"||e.key===" "&&!find)){
      e.preventDefault();
      if(rows[at]){capsule.focus();rows[at].click();}
    }
  });
  capsule.addEventListener("keydown",e=>{if(e.key==="ArrowDown"&&!open){e.preventDefault();showPanel();}});
  // Browsers keep Ctrl with a number for their own tabs. The number belongs to the workspace, whatever the panel shows.
  addEventListener("keydown",e=>{
    const id=e.altKey&&!e.ctrlKey&&!e.metaKey&&!e.shiftKey&&!e.repeat&&/^Digit[1-9]$/.test(e.code)&&spaces[e.code.at(-1)-1];
    if(!id||document.querySelector("dialog[open]"))return;
    e.preventDefault();shut();go(id);
  });
  addEventListener("resize",()=>{if(open)place();});

  function show(id,before=now){
    now=id;
    if(before!==id)recent=[id,...recent.filter(s=>s!==id)];
    faces=seats(faces,recent,id,before,tiny.matches?0:phone.matches?1:slim.matches?2:3);
    if(before!==id)try{localStorage.setItem(KEY,JSON.stringify({recent,faces}));}catch{/* Private window: this page still remembers. */}
    paint();
  }
  for(const size of [tiny,phone,slim])size.addEventListener("change",()=>{if(now)show(now);});
  // The compact bar can make room for quota warnings by hiding the whole row.
  function hideFaces(hidden){
    if(facesHidden===hidden)return;
    facesHidden=hidden;
    paint();
  }
  return {show:id=>{if(id!==now)show(id);else paint();},paint,hideFaces};
}
