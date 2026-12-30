// Around her: the name of the chat she stands for above her head, an arrow at each side when a pointer moves over her, and
// on a right click all chats. The page's helper uses it.
// ring.css draws it and has the same sizes.
import {tr} from "./lang.js";
const NOTCH=40,PAUSE=140;
// The arrows stay a moment after the pointer has left, so that the way to them is no loss, and longer while it only rests.
const LINGER=700,RESTS=2000;
// The signs are drawn, so they are the same in every font.
// Written only if it is another one: she looks every five seconds, and the browser styles anew what is written.
const put=(el,values)=>{for(const key in values)if(el[key]!==values[key])el[key]=values[key];};
const mark=(el,name,value)=>{if(el.getAttribute(name)!==value)el.setAttribute(name,value);};
const sign=path=>`<svg viewBox="0 0 24 60" aria-hidden="true"><path d="${path}"/></svg>`;
// The name's height, and how far the arrows stand out at her sides.
export const TAG=22,OUT=30;
// How long the arrows stay after a finger, which cannot rest above her.
export const TOUCHED=4000;
// Where one arrow would leave the free room, both move in over her sides.
export const reach=(her,room)=>Math.round(Math.max(0,Math.min(OUT,her.l-room.l,room.r-her.r)));

// Next to `id` on one side, around the end.
export function beside(ids,id,way){
  const at=Math.max(0,ids.indexOf(id));
  return ids[(at+way+ids.length)%ids.length];
}
// The nearest chat with news on each side. Every one counts on its shorter side only, at equal distance on the right.
export function news(ids,id,fresh){
  const at=Math.max(0,ids.indexOf(id)),n=ids.length,near={left:"",right:""};
  for(let far=1;far<=n/2;far++){
    const right=ids[(at+far)%n],left=ids[(at-far+n)%n];
    if(!near.right&&fresh(right))near.right=right;
    if(!near.left&&left!==right&&fresh(left))near.left=left;
  }
  return near;
}
// How many stand beside each other when all are shown. The last row is never almost empty.
export const columns=n=>n<5?n:[5,6,9].includes(n)?3:4;
// The room all of them take. ring.css has the same numbers.
export const CELL={width:74,height:68},EDGE=8,ROWS=5;
export function grid(n){
  const across=columns(n),down=Math.min(ROWS,Math.ceil(n/across));
  return {width:across*CELL.width+2*EDGE,height:down*CELL.height+2*EDGE};
}

// girl is she herself: the wheel over her and the keys while she has the focus turn as well. pick(id) is a choice, turn(id)
// a step to a neighbour. face(place,id) draws the head of a chat into place. out() is the reach for the arrows where she
// stands. opened(on) tells that all chats are shown or put away again: the caller gives `all` its place. left() tells that
// nobody is with her any more: held() has ended.
export function ring({girl,pick,turn,face,out,opened,left:leave}){
  const bar=document.createElement("div"),all=document.createElement("div");
  let list=[],open=false,pointed=null,keyed=false,leaving=0,rolled=0,last=0,stepped=0;
  const make=(kind,label)=>{
    const button=document.createElement("button");
    button.type="button";button.className=kind;
    if(label)button.setAttribute("aria-label",label);
    return button;
  };
  const filled=button=>{button.append(document.createElement("span"),document.createElement("small"));return button;};
  const left=make("rg-way"),name=document.createElement("span"),right=make("rg-way"),ways=[left,right];
  bar.className="ring";all.className="ring-all";all.hidden=true;
  for(const [box,label] of [[bar,tr`Talk to someone else`],[all,tr`All chats`]]){box.setAttribute("role","group");box.setAttribute("aria-label",label);}
  left.innerHTML=sign("M18 4 6 30l12 26");right.innerHTML=sign("M6 4l12 26L6 56");
  // She has a label of her own for those who cannot see the name.
  name.className="rg-name";name.setAttribute("aria-hidden","true");
  girl.setAttribute("aria-haspopup","true");
  bar.append(name,left,right);

  const ids=()=>list.map(t=>t.id),fresh=id=>list.find(t=>t.id===id).dot==="new";
  // The arrows know where news is, so every way of turning asks them.
  const step=way=>turn((way<0?left:right).dataset.to);
  function unfold(on,focus=false){
    if(on===open||on&&!list.length)return;
    open=on;all.hidden=!on;
    girl.setAttribute("aria-expanded",on);
    opened(on);
    if(focus)(on?all.querySelector("[aria-pressed=true]")||all.firstChild:girl).focus({preventScroll:true});
  }
  // Somebody is with her: a pointer, moving or not, or the keyboard, or one of them a moment ago.
  const held=()=>!!pointed||keyed||!!leaving,pressed=()=>!!pointed||keyed;
  function go(ms){
    clearTimeout(leaving);
    leaving=setTimeout(()=>{
      leaving=0;
      // On an arrow the next click must hit it.
      if(ways.includes(pointed)||keyed&&ways.includes(document.activeElement))return;
      bar.classList.remove("near");
      if(!held())leave?.();
    },ms);
  }
  // Every movement shows the arrows.
  function stir(){fit();bar.classList.add("near");go(RESTS);}
  // The caller tells every movement of a pointer over her or an arrow with that node, and null when it has left.
  // The focus is followed here, and its loss only ends what the keyboard began.
  function near(node,ms=LINGER){pointed=node;if(node)stir();else go(ms);}
  const fit=()=>bar.style.setProperty("--out",out()+"px");
  const hint=t=>t.title+({new:" · "+tr`new answer`,busy:" · "+tr`Busy`}[t.dot]||"");
  function fill(button,t){
    put(button.dataset,{target:t.id,space:t.space||t.id,dot:t.dot});
    face(button.firstChild,t.id);
  }
  // list has id, title, name (short), dot (new, busy or empty) and space of every chat in the fixed order.
  function paint(chats,id){
    list=chats;
    const me=list.find(t=>t.id===id)||list[0],fro=news(ids(),id,fresh);
    bar.classList.toggle("lone",list.length<2);
    put(name.dataset,{target:me.id,space:me.space||me.id,
    // A new answer of her own chat comes first. After that a ring tells that somebody else has one, and the arrow with the
    // dot leads there. Work is to be seen from what she does as well.
      dot:me.dot==="new"?"new":fro.left||fro.right?"else":me.dot});
    const word=document.createElement("b");
    word.textContent=me.name||me.title;
    if(name.textContent!==word.textContent)name.replaceChildren(word);
    for(const [button,side,way,word] of [[left,"left",-1,tr`Previous`],[right,"right",1,tr`Next`]]){
      const to=list.find(t=>t.id===(fro[side]||beside(ids(),id,way)));
      put(button.dataset,{to:to.id,dot:fro[side]?"new":""});
      mark(button,"aria-label",fro[side]?hint(to):tr`${word}: ${to.title}`);
    }
    if(all.dataset.key!==ids().join()){
      all.dataset.key=ids().join();
      all.replaceChildren(...list.map(()=>filled(make(""))));
      all.style.setProperty("--across",columns(list.length));
    }
    list.forEach((t,n)=>{
      const button=all.children[n];
      fill(button,t);
      // Two lines hold about 20 letters. A longer name gives way to the short one, and the label keeps the whole one.
      put(button.lastChild,{textContent:t.title.length>20&&t.name||t.title});
      put(button,{title:hint(t)});mark(button,"aria-label",hint(t));mark(button,"aria-pressed",String(t.id===id));
    });
  }

  // A pointer that presses an arrow may still pull her away, so the caller decides with step(). This is the keyboard.
  bar.addEventListener("click",e=>{if(!e.detail&&ways.includes(e.target))step(e.target===left?-1:1);});
  all.addEventListener("click",e=>{
    const button=e.target.closest("button");
    if(!button)return;
    unfold(false);pick(button.dataset.target);
  });
  // One notch of a wheel is one step. A touchpad sends many small ones.
  const wheel=e=>{
    if(bar.hidden)return;
    e.preventDefault();stir();
    const by=e.deltaY||e.deltaX;
    rolled=(e.timeStamp-last>300?0:rolled)+(e.deltaMode?Math.sign(by)*NOTCH:by);
    last=e.timeStamp;
    if(Math.abs(rolled)<NOTCH||last-stepped<PAUSE)return;
    stepped=last;
    step(rolled);rolled=0;
  };
  for(const node of [girl,...ways]){
    node.addEventListener("wheel",wheel,{passive:false});
    node.addEventListener("focus",()=>{if(node.matches(":focus-visible")){keyed=true;stir();}});
    node.addEventListener("blur",()=>{if(keyed){keyed=false;go(LINGER);}});
  }
  all.addEventListener("contextmenu",e=>e.preventDefault());
  const arrows={ArrowLeft:-1,ArrowRight:1};
  for(const node of [girl,...ways])node.addEventListener("keydown",e=>{
    if(bar.hidden)return;
    stir();
    if(e.key==="ContextMenu"||e.key==="F10"&&e.shiftKey){e.preventDefault();unfold(true,true);}
    else if(arrows[e.key]){e.preventDefault();step(arrows[e.key]);}
  });
  all.addEventListener("keydown",e=>{
    const buttons=[...all.children],across=columns(buttons.length),at=buttons.indexOf(document.activeElement);
    const to=at+({...arrows,ArrowUp:-across,ArrowDown:across}[e.key]||0);
    if(at<0||to===at)return;
    e.preventDefault();
    buttons[to]?.focus();
  });
  // A press anywhere else puts them away, and so does Escape, which then does nothing else.
  addEventListener("pointerdown",e=>{if(open&&!all.contains(e.target))unfold(false);},true);
  addEventListener("keydown",e=>{
    if(!open||e.key!=="Escape")return;
    e.preventDefault();e.stopPropagation();
    unfold(false,all.contains(document.activeElement));
  },true);

  return {bar,all,ways,paint,unfold,near,held,pressed,fit,step,opened:()=>open};
}
