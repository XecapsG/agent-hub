// The launcher of the small window: a character who shows what the chosen controller does, or a plain round button.
// She only knows what the page already knows. Her lines are fixed and say nothing about the work.
import {tr} from "./lang.js";
import {controllerStatus} from "./rules.js";
import {called,toRead} from "./shown.js";
import {esc,fold,opt} from "./ui.js";
import {DESKTOP} from "./desktop.js";
import {film} from "./film.js";
import {actor,ALONE,any,HELLO,LINES,mood as feeling,NAMES,PACE,PAUSE,QUIET} from "./manner.js";
import {high} from "./phone.js";
import {burst} from "./sparks.js";
import {OUT,reach,ring,TAG,TOUCHED} from "./ring.js";
import {findRoom,meets,next,rect,spring,within} from "./spring.js";
import {DIZZY,LEVELS,replies,shape,THROW,trail} from "./touch.js";

// The Windows program has a character of her own on the desktop, so in its pages this one waits until she is wanted.
const KEY=document.documentElement.dataset.hub+(DESKTOP?"-helper-desktop":"-helper");
// Pictures are /img/<character>_<pose>.webp. A pose without a picture falls back to idle, and a character without
// pictures to the avatar. The owner gives each target a character. The model at work is named in the chat, not by her.
const characters={...NAMES,whale:tr`Moving boxes`};
// The earlier whale of the storage page has names of her own.
const own={whale:{working:"plan",error:"full"}};
const moods={working:tr`Busy`,error:tr`Offline`,done:tr`Just answered`};
const loaded=new Map(),again=new Set();
const put=(el,values)=>{for(const key in values)if(el[key]!==values[key])el[key]=values[key];};
const SWIPE=180;
let round=0;
function exists(url){
  if(!loaded.has(url))loaded.set(url,new Promise(done=>{
    const image=new Image();
    image.onload=()=>done(true);
    // The server may only be busy, so ask once more. After that the picture counts as missing until the next load.
    image.onerror=()=>{
      done(false);
      if(!again.has(url))setTimeout(()=>{loaded.delete(url);round++;},20000);
      again.add(url);
    };
    image.src=url;
  }));
  return loaded.get(url);
}
async function picture(who,pose){
  // Walking and hanging from a hand exist as movements only.
  if(["walk","carried"].includes(pose))pose="idle";
  for(const name of new Set([own[who]?.[pose]||pose,"idle"])){
    const url=`/img/${who}_${name}.webp`;
    if(await exists(url))return url;
  }
  return "";
}

// A very soft tick, only for those who switch it on.
let audio=null;
function tick(low){
  try{
    audio||=new AudioContext();
    audio.resume();
    const at=audio.currentTime,tone=audio.createOscillator(),loud=audio.createGain();
    tone.frequency.setValueAtTime(low?420:760,at);
    tone.frequency.exponentialRampToValueAtTime(low?300:1120,at+.05);
    loud.gain.setValueAtTime(.0001,at);
    loud.gain.exponentialRampToValueAtTime(.05,at+.008);
    loud.gain.exponentialRampToValueAtTime(.0001,at+.1);
    tone.connect(loud).connect(audio.destination);
    tone.start(at);tone.stop(at+.12);
  }catch{/* No sound on this device. */}
}

// tap() opens or closes the window, pick(id) opens it for one target, and turn(id) only lets her stand for it, unless the
// window is open: then it changes as well. resized() and switched() tell the
// window that her size or a setting changed, taken() and dropped() that the owner picks her up and puts her down.
// quiet() is false while the owner dictates.
// wears(id) is the AI whose face the owner chose for a chat, or nothing.
export function startHelper({targets,name,portrait,wears,tap,pick,turn:change,resized,taken,dropped,switched,quiet}){
  // at is where the owner left her, as shares of the screen. chats: on, off, or empty for the usual choice.
  // feel is one of the LEVELS of touch.js.
  const mine={on:!DESKTOP,size:110,at:null,chats:"",walks:true,feel:"lively",sound:false,cast:{}};
  function saved(){
    try{return JSON.parse(localStorage.getItem(KEY))||{};}catch{return {};}
  }
  const initial=saved();
  for(const key of Object.keys(mine))if(initial[key]!=null&&typeof initial[key]===typeof mine[key])mine[key]=initial[key];
  // Another tab may have changed a different setting or another chat's character.
  function keep(key,id){
    const next={...saved()};
    next[key]=key==="cast"?{...next.cast,[id]:mine.cast[id]}:mine[key];
    try{localStorage.setItem(KEY,JSON.stringify(next));}catch{/* This page still remembers. */}
  }
  // A session that a project connects itself wears the face of its model, unless the owner chose another. So does a chat for
  // whose AI the owner chose a face.
  const who=id=>{
    const row=targets.find(t=>t.id===id),pet=row?.ai||wears(id)||row?.pet;
    return Object.hasOwn(characters,mine.cast[id])?mine.cast[id]:actor(id,targets.findIndex(t=>t.id===id),pet?{[id]:pet}:{});
  };
  const narrow=matchMedia("(max-width:730px)"),low=matchMedia("(max-height:540px)"),calm=matchMedia("(prefers-reduced-motion:reduce)"),touch=matchMedia("(hover:none)");
  const level=()=>mine.on&&!calm.matches&&Object.hasOwn(LEVELS,mine.feel)?LEVELS[mine.feel]:LEVELS.off;
  const root=document.createElement("div");
  root.id="helper";root.hidden=true;
  root.innerHTML=`<p class="hp-line" role="status" hidden></p>
    <button type="button" id="floatingOpen"><span class="hp-body"><img alt="" draggable="false" hidden><canvas hidden></canvas></span><span></span></button>`;
  const [line,girl]=root.children,[body,plain]=girl.children,[image,canvas]=body.children;
  const chats=ring({girl,pick,turn:change,face(spot,id){if(!root.hidden)head(spot,id);},out,opened(on){if(on){line.hidden=true;stop();spread();}},left:()=>resized()});
  root.append(chats.bar,chats.all);
  let now={id:targets[0].id,open:false,here:false,fresh:new Set()},walls=[],sizes=null,shown=false;
  let drawn="",touched=Date.now(),greeting=0,quietLine=0,carried=0,drag=null,strokes=[],swallow=false,walk=null,walked=Date.now();
  let turns=0;
  const answered=new Map(),busy=new Map(),hand=trail();
  // The drawn movement takes the place of the still picture wherever there is one.
  const acting=film(canvas,{
    watched:()=>!root.hidden&&mine.on&&!document.querySelector("dialog[open]:not(#sheet),main:is(.showList,.showBrief)"),
    shown(on){canvas.hidden=!on;root.classList.toggle("film",on);}});

  // The pages keep some room for her. The style sheets hear of her by this class.
  const stands=()=>document.body.classList.toggle("with-helper",!root.hidden&&!root.classList.contains("plain"));
  function pose(id,at){
    const {state}=controllerStatus(id);
    if(drag?.on)return "carried";
    if(walk?.way)return "walk";
    if(performance.now()<greeting)return "wave";
    return feeling({state,answered:answered.get(id),busy:busy.get(id),touched,now:at});
  }
  async function draw(id,mood){
    const face=portrait(id),key=[mine.on,who(id),mood,face,round].join("\n");
    if(key===drawn)return;
    drawn=key;
    const url=mine.on?await picture(who(id),mood):"";
    if(key!==drawn)return;
    if(url)image.src=url;
    else plain.innerHTML=face;
    body.hidden=image.hidden=!url;plain.hidden=!!url;
    root.classList.toggle("plain",!url);root.classList.toggle("off",!mine.on);stands();
    if(url)acting.use(who(id));
  }
  // The small heads are the faces the owner knows from the list. A target without one shows its character.
  async function head(spot,id){
    const face=portrait(id),key=who(id)+round+face;
    if(spot.dataset.key===key)return;
    spot.dataset.key=key;
    if(/class="portrait \w+ f\d/.test(face)){spot.innerHTML=face;return;}
    const url=await picture(who(id),"idle");
    if(spot.dataset.key!==key)return;
    if(!url){spot.innerHTML=face;return;}
    const crop=document.createElement("i");
    crop.className="rg-head";crop.style.backgroundImage=`url("${url}")`;
    spot.replaceChildren(crop);
  }
  function paint(change){
    Object.assign(now,change);
    const at=Date.now();
    for(const {id} of targets)if(controllerStatus(id).state==="active")busy.set(id,at);
    const mood=pose(now.id,at),news=now.fresh.has(now.id);
    put(root.dataset,{pose:mood,space:targets.find(t=>t.id===now.id).parent||now.id});
    const wide=Math.min(within(mine.size,90,130),low.matches?64:narrow.matches||now.here?96:130)+"px";
    if(root.style.getPropertyValue("--girl")!==wide)root.style.setProperty("--girl",wide);
    if(chats.bar.hidden===mine.on){chats.bar.hidden=!mine.on;sizes=null;}
    if(!mine.on)line.hidden=true;
    girl.classList.toggle("fresh",news&&!mine.on);
    const what=now.open?tr`Close the mini chat`:now.same?tr`Go on talking to ${name(now.id)}`:tr`Open the mini chat and talk to ${name(now.id)}`;
    // No title: its box would lie over the arrows.
    const spoken=what+(news?tr`. New answer`:moods[mood]?tr`. ${moods[mood]}`:"")+(mine.on?tr`. Scroll or use the left and right keys to switch, right-click or press the menu key to see everyone`:"");
    if(girl.getAttribute("aria-label")!==spoken)girl.setAttribute("aria-label",spoken);
    chats.paint(targets.map(t=>({id:t.id,title:called(t),name:t.short||t.ai&&called(t).split(" · ")[0],space:t.parent,
      dot:now.fresh.has(t.id)?"new":controllerStatus(t.id).state==="active"?"busy":""})),now.id);
    // Out of sight, as in a chat on a phone, she needs no pictures. After show() comes another call.
    if(root.hidden)return;
    draw(now.id,mood);
    acting.show(mood);
  }
  function move(kind){
    girl.classList.remove("hop","stretch","dizzy");
    void girl.offsetWidth;
    girl.classList.add(kind);
  }
  // The picture arrives later than the button, the button without her is smaller, and a font may come late.
  const sized=new ResizeObserver(()=>{sizes=null;if(girl.offsetWidth)acting.size(girl.offsetWidth);resized();});
  sized.observe(girl);
  girl.addEventListener("animationend",()=>girl.classList.remove("hop","stretch","dizzy"));
  function say(text){
    if(!mine.on||root.hidden)return;
    clearTimeout(quietLine);
    line.textContent=text;line.hidden=false;
    aim();
    quietLine=setTimeout(()=>{line.hidden=true;},3800);
  }
  function wave(){
    greeting=performance.now()+HELLO;
    paint();
    setTimeout(paint,HELLO+50);
  }
  function pat(){
    const hour=new Date().getHours();
    move("hop");wave();
    say(any(hour<5&&Math.random()<.5?LINES.late:LINES.pat));
  }

  // The line at the lower edge of an iPhone belongs to the system.
  const system=getComputedStyle(document.body);
  const area=()=>({l:4,t:4,r:innerWidth-4,b:high()-4-(parseFloat(system.scrollPaddingBottom)||0)});
  const chatty=()=>mine.chats?mine.chats==="on":!narrow.matches,inChats=()=>mine.on&&chatty();
  const motion=spring(({x,y,turn,press},busy)=>{
    root.style.translate=`${x}px ${y}px`;
    girl.style.rotate=turn?turn.toFixed(2)+"deg":"";
    body.style.scale=shape(press);
    root.classList.toggle("moving",busy);
    if(!busy&&!drag)girl.style.transformOrigin="";
  });
  function measure(){
    return sizes||={girl:{w:girl.offsetWidth,h:girl.offsetHeight},top:mine.on?TAG:0};
  }
  // She and the name above her head.
  const whole=({x,y})=>{const {girl:{w,h},top}=measure();return rect(x,y-top,w,h+top);};
  // Where the owner left her. At first she stands in the lower right corner with room for the arrow beside her.
  function home(){
    const {girl:{w,h}}=measure(),{l,t,r,b}=area();
    if(walk)return {x:walk.from.x+walk.gone,y:walk.from.y};
    return mine.at?{x:l+within(mine.at.x,0,1)*(r-l-w),y:t+within(mine.at.y,0,1)*(b-t-h)}
      :{x:r-w-(mine.on?OUT:0)-6,y:b-h-8};
  }
  let found=null;
  function beside(box,first){
    // It comes for a moment, so it may lie over the page, but not over what she never covers.
    const {l,t}=next({w:box.offsetWidth,h:box.offsetHeight},whole(found),walls.filter(wall=>wall.weight>=1e9),area(),first);
    box.style.left=l-found.x+"px";box.style.top=t-found.y+"px";
  }
  const aim=()=>{if(found&&!line.hidden)beside(line);};
  // All chats open towards the side with room. She herself stays where she is.
  const spread=()=>{if(found&&chats.opened())beside(chats.all);};
  // How far the arrows may stand out here: up to the edge of the page, and to a window beside her.
  function out(){
    if(!found)return OUT;
    const her=whole(found),room=area();
    for(const wall of walls)if(wall.t<her.b&&wall.b>her.t){
      if(wall.r<=her.l)room.l=Math.max(room.l,wall.r);
      if(wall.l>=her.r)room.r=Math.min(room.r,wall.l);
    }
    return reach(her,room);
  }
  function stand(want,blocks,jump){
    found=findRoom(want,measure(),blocks,area());
    motion.to(Math.round(found.x),Math.round(found.y),jump);
    aim();spread();chats.fit();
    return {...whole(found),off:Math.hypot(found.x-want.x,found.y-want.y)};
  }
  // Whether she lies over the field in which the owner is typing.
  function covers(){
    const field=document.activeElement;
    // A finger is gone once it is up. Only the arrows stay for a while, and no reason to stand on Send meanwhile.
    if(found&&touch.matches&&!chats.pressed()&&walls.some(wall=>wall.weight>=1e9&&meets(whole(found),wall)))return true;
    if(!found||!field?.matches("textarea,input,[contenteditable]"))return false;
    const {x,y,width,height}=field.getBoundingClientRect();
    return meets(whole(found),rect(x,y,width,height));
  }
  // The place nearest to her own where she covers none of these walls. The owner's hand goes first: she never leaves
  // from under a pointer that is about to press her or an arrow. ring() calls when it is gone, and then she goes. Only
  // for the words being typed, or if she must (now), she goes at once.
  function place(blocks,now){
    walls=blocks;
    if(root.hidden||drag?.on||motion.flying())return null;
    const first=!shown;
    shown=true;
    if(first||now||!chats.held()||covers())return stand(home(),walls,first);
    return {...stand({...motion.goal},[]),off:Infinity};
  }
  // She stays for good where she has been moved to.
  function rest(){
    if(!found)return;
    const {girl:{w,h}}=measure(),{l,t,r,b}=area();
    mine.at={x:within((found.x-l)/Math.max(1,r-l-w),0,1),y:within((found.y-t)/Math.max(1,b-t-h),0,1)};
    keep("at");
  }
  // A short walk to one side and back, while nobody needs the page. She never crosses text or pictures.
  function blank(l,t,r,b){
    for(let y=t+6;y<b;y+=14)for(let x=l+6;x<r;x+=14){
      const node=document.elementsFromPoint(x,y).find(n=>!root.contains(n));
      if(!node||node.matches("img,video,canvas,svg,path,input,textarea,button,a,select")||[...node.childNodes].some(n=>n.nodeType===3&&n.data.trim()))return false;
    }
    return true;
  }
  function wander(){
    if(walk||drag||chats.opened()||chats.held()||!mine.on||!mine.walks||!acting.knows("walk")||root.dataset.pose!=="idle"||root.classList.contains("moving")||!quiet()||
      Date.now()-Math.max(touched,walked)<ALONE||Date.now()-walked<PAUSE||document.querySelector("dialog[open]"))return;
    walked=Date.now();
    const {x,y}=found,screen=area();
    // The figure and her name need the room on the whole way.
    const all=whole(found),free=(from,to)=>from>=screen.l&&to<=screen.r&&blank(from,all.t,to,all.b)&&
      !walls.some(wall=>wall.l<to&&wall.r>from&&wall.t<all.b&&wall.b>all.t);
    const ways=[];
    for(const far of [190,130,80]){
      if(free(all.l-far,all.r))ways.push(-far);
      if(free(all.l,all.r+far))ways.push(far);
      if(ways.length)break;
    }
    if(!ways.length)return;
    walk={from:{x,y},gone:0,to:any(ways),way:0,back:false,last:performance.now(),since:performance.now(),wait:0};
    walk.way=Math.sign(walk.to);
    paint();step(walk.last);
  }
  function step(time){
    if(!walk)return;
    const gone=Math.min(.5,(time-walk.last)/1000);
    walk.last=time;
    if(document.hidden||!quiet()||root.hidden)return stop();
    if(chats.held()||time<walk.wait){if(walk.way){walk.way=0;paint();}}
    else{
      const goal=walk.back?0:walk.to,way=Math.sign(goal-walk.gone);
      if(walk.way!==way){walk.way=way;walk.since=time;paint();}
      acting.face(way);
      // Her feet move first.
      if(way&&acting.playing()!=="walk"&&time-walk.since>15000)return stop();
      if(acting.playing()==="walk"){
        walk.gone+=way*Math.min(PACE*gone,Math.abs(goal-walk.gone));
        stand(home(),walls);
      }
      if(walk.gone===goal){
        if(walk.back)return stop();
        walk.back=true;walk.wait=time+4000;
      }
    }
    requestAnimationFrame(step);
  }
  // Somebody is back: she goes home at once.
  function turn(){walk.back=true;walk.wait=0;}
  function stop(){
    if(!walk)return;
    const far=walk.gone;
    walk=null;walked=Date.now();
    acting.face(0);paint();
    if(far)place(walls);
  }
  // way is the side of an arrow that was pressed. Pulled away from there she comes along all the same.
  // What lies under a finger and can be scrolled.
  function under(x,y){
    for(let node=document.elementsFromPoint(x,y).find(n=>!root.contains(n));node;node=node.parentElement)
      if(node.scrollHeight>node.clientHeight+1&&/auto|scroll/.test(getComputedStyle(node).overflowY))return node;
    return null;
  }
  function press(e,way=0){
    swallow=false;
    if(!e.isPrimary||e.button)return;
    const caught=motion.caught();
    // Caught in the air, this is her place from now on. The page may ask for it while the hand still holds her.
    if(caught){stand({...motion.goal},[]);rest();}
    // Resting on her is a pat. A finger has no right button, so for a finger it shows all chats.
    drag={id:e.pointerId,caught,way,x:e.clientX,y:e.clientY,from:{...motion.at},on:false,since:e.timeStamp,
      hold:mine.on?setTimeout(()=>{
        if(!drag||drag.on)return;
        swallow=true;
        if(e.pointerType==="touch")chats.unfold(true);else if(!way)pat();
      },550):0};
    girl.setPointerCapture(e.pointerId);
    if(!way)motion.squeeze(level().squeeze);
  }
  girl.addEventListener("pointerdown",e=>press(e));
  chats.ways.forEach((arrow,n)=>arrow.addEventListener("pointerdown",e=>press(e,n?1:-1)));
  // Her answer to a tap: sparks from the finger and one movement after the other. The window opens at the same time.
  function reply(e){
    const {sparks}=level(),{x,y}=motion.at,{h}=measure().girl;
    if(mine.on&&mine.sound)tick();
    // From the keyboard there is no point to start from.
    if(!sparks||!e.detail)return false;
    burst(who(now.id),e.clientX,e.clientY,sparks,h);
    if(e.pointerType==="touch")navigator.vibrate?.(8);
    root.dataset.answer=acting.answer(replies((e.clientY-y)/h,turns++));
    if(!root.dataset.answer)move("hop");
    return !!root.dataset.answer;
  }
  // The end of a throw or of a catch: from here on this is her place, unless something important lies there.
  function settle(){stand({...motion.goal},[]);rest();dropped();}
  function toss(way){
    const {l,t,r,b}=area(),{girl:{w,h},top}=measure();
    chats.near(null,0);
    motion.throw({way,body:{x:0,y:-top,width:w,height:h+top},areas:[{x:l,y:t,width:r-l,height:b-t}],
      bump(){if(mine.sound)tick(true);},
      landed(hit){
        settle();
        if(hit<=DIZZY)return;
        if(!acting.answer(["dizzy"],true))move("dizzy");
        say(any(LINES.dizzy));
      }});
  }
  girl.addEventListener("pointermove",e=>{
    if(!drag){
      if(e.pointerType!=="mouse")return;
      // She leans a little towards the mouse. Stroking her head with it is a pat as well.
      if(level().squeeze)body.style.rotate=(within((e.clientX-motion.at.x)/girl.offsetWidth-.5,-.5,.5)*7).toFixed(1)+"deg";
      if(Math.abs(e.movementX)<2)return;
      const at=Date.now(),way=Math.sign(e.movementX);
      strokes=strokes.filter(s=>at-s.at<1400);
      if(strokes.at(-1)?.way!==way)strokes.push({way,at});
      if(strokes.length>=5&&mine.on){strokes=[];pat();}
      return;
    }
    if(e.pointerId!==drag.id)return;  // A second finger.
    const dx=e.clientX-drag.x,dy=e.clientY-drag.y;
    hand.add(e.clientX,e.clientY,performance.now());
    if(drag.page){
      drag.page.scrollTop-=e.clientY-drag.last;
      drag.last=e.clientY;
      return;
    }
    if(!drag.on){
      if(Math.hypot(dx,dy)<6)return;
      // A thumb that goes up or down at once wants to read on and only began on top of her. She is taken after a moment, or sideways.
      const page=e.pointerType==="touch"&&!drag.caught&&e.timeStamp-drag.since<SWIPE&&Math.abs(dy)>Math.abs(dx)&&under(e.clientX,e.clientY);
      if(page){
        clearTimeout(drag.hold);
        swallow=true;motion.squeeze(0);
        Object.assign(drag,{page,last:e.clientY});
        page.scrollTop-=dy;
        return;
      }
      drag.on=true;swallow=true;
      clearTimeout(drag.hold);
      root.classList.add("carried");
      // She hangs from the point where she was taken.
      stop();taken();motion.squeeze(0);
      body.style.rotate="";
      const r=root.getBoundingClientRect(),{w,h}=measure().girl,grab=acting.grab(),point=[drag.x-r.left,drag.y-r.top];
      const [x,y]=grab?[grab[0]*w,grab[1]*h]:point;
      girl.style.transformOrigin=`${x}px ${y}px`;
      // Taken by the collar, she comes up to the hand.
      drag.from.x+=point[0]-x;drag.from.y+=point[1]-y;
      acting.hold(true);motion.hold();paint();
      if(Date.now()-carried>60000){carried=Date.now();say(any(LINES.carried));}
    }
    drag.to={x:drag.from.x+dx,y:drag.from.y+dy};
    stand(drag.to,[]);
  });
  // While text of the page is selected, the browser would drag that text instead of her and take the pointer away.
  root.addEventListener("dragstart",e=>e.preventDefault());
  // The last one comes alone when she is hidden under the hand.
  for(const kind of ["pointerup","pointercancel","lostpointercapture"])girl.addEventListener(kind,e=>{
    if(e.pointerId!==drag?.id)return;
    clearTimeout(drag.hold);
    if(kind!=="pointerup")swallow=false;  // No click follows, so the next one is meant.
    const {on,caught,way:arrow,page}=drag,way=hand.speed(performance.now());
    drag=null;
    motion.squeeze(0);
    if(page){
      if(kind==="pointerup"&&Math.abs(way.y)>200)page.scrollBy({top:-way.y*.35,behavior:"smooth"});
      setTimeout(()=>{swallow=false;},60);
      return;
    }
    if(!on){
      // Caught in the air and let go again: she stays right there, and no window opens.
      if(caught){swallow=kind==="pointerup";settle();}
      // The click that follows belongs to the arrow, whichever of the two gets it.
      if(arrow&&!swallow&&kind==="pointerup"){swallow=true;setTimeout(()=>{swallow=false;},60);chats.step(arrow);}
      return;
    }
    root.classList.remove("carried");
    acting.hold(false);paint();
    if(kind==="pointerup"&&level().throws&&Math.hypot(way.x,way.y)>THROW)return toss(way);
    rest();motion.drop();dropped();
  });
  girl.addEventListener("pointerenter",()=>acting.near(level().sparks?[replies(0,turns)[0],"giggle"]:[]));
  girl.addEventListener("pointerleave",()=>{body.style.rotate="";});
  for(const node of [girl,...chats.ways]){
    // Under a finger the arrows come as well, and stay for a while after it.
    for(const kind of ["pointerenter","pointermove"])node.addEventListener(kind,()=>chats.near(node));
    node.addEventListener("pointerleave",e=>chats.near(null,e.pointerType==="touch"?TOUCHED:undefined));
    node.addEventListener("contextmenu",e=>{
      e.preventDefault();
      if(e.pointerType!=="touch")chats.unfold(true);
    });
  }
  girl.onclick=e=>{
    if(swallow){swallow=false;return;}
    if(!reply(e)&&!now.open)wave();
    tap();
  };
  for(const kind of ["pointermove","pointerdown","keydown","wheel"])addEventListener(kind,()=>{
    const away=Date.now()-touched;
    touched=Date.now();
    if(walk&&!walk.back)turn();
    if(away<QUIET||root.hidden)return;
    move("stretch");wave();say(any(LINES.back));
  },{passive:true,capture:true});
  // The last choice counts: a new face for a chat also ends a character that was set here before.
  document.addEventListener("face",({detail:id})=>{const {[id]:_,...rest}=mine.cast;mine.cast=rest;keep("cast",id);paint();
    for(const field of document.querySelectorAll("#helperSettings [data-cast]"))field.value=who(field.dataset.cast);
  });
  addEventListener("input",()=>{if(chats.held()&&covers())resized();},true);
  setInterval(()=>{if(!document.hidden&&!root.hidden){paint();wander();}},5000);

  return {root,paint,place,rest,inChats,head,
    show(on){
      const first=on&&!drawn,came=on&&root.hidden;
      root.hidden=!on;stands();
      if(!on){line.hidden=true;shown=false;stop();chats.unfold(false);}
      if(first)wave();
      // On a phone the window hides her. When she comes back, the arrows say once more that there are others.
      else if(came&&touch.matches){chats.near(girl);chats.near(null,TOUCHED);}
    },
    // A finished answer. She is proud of it for a while.
    done(id){
      answered.set(id,Date.now());
      if(!root.hidden)move("hop");
    },
    plain:()=>!mine.on,
    // The part of the settings that belongs to her. `chat`: the one that is open comes first, the others stand below.
    settings(chat){
      const box=document.createElement("section"),cast=t=>`<label><span>${toRead(t.title,t.parent&&t.id)}</span><select data-cast="${esc(t.id)}">${Object.entries(characters).map(([id,label])=>opt(id,label,id===who(t.id))).join("")}</select></label>`;
      const mineNow=()=>!mine.on?"none":chatty()?"all":"pages";
      box.id="helperSettings";
      box.innerHTML=`<label><span>${tr`Show the character`}</span><select data-set="where">${[["none",tr`Hidden`],["pages",tr`Outside the chat pages`],["all",tr`On every page`]].map(([id,label])=>opt(id,label,id===mineNow())).join("")}</select><small>${DESKTOP?tr`There is already one on your desktop, so here it is off by default and only a round button stays.`:tr`Tap her for the small window, hold to drag her. Hidden, she leaves a round button.`}</small></label>
        <div class="hp-cast">${targets.filter(t=>t.id===chat).map(cast).join("")}</div>`;
      const bind=root=>{for(const field of root.querySelectorAll("[data-cast]"))field.onchange=()=>{mine.cast={...mine.cast,[field.dataset.cast]:field.value};keep("cast",field.dataset.cast);paint();};};
      box.append(fold(tr`More`,()=>{
        const rest=document.createElement("div");
        rest.innerHTML=`<label hidden><input type="checkbox" data-set="walks">${tr`Let her walk a few steps when the page is idle`}</label>
        <label><span>${tr`Playfulness`}</span><select data-set="feel">${Object.entries(LEVELS).map(([id,{label}])=>opt(id,label,id===mine.feel)).join("")}</select></label>
        <label><input type="checkbox" data-set="sound">${tr`A soft sound when you click her`}</label>
        <label><span>${tr`Size`}</span><input type="range" min="90" max="130" step="5" aria-label="${tr`Size of the character`}"></label>
        <div class="hp-cast">${targets.filter(t=>t.id!==chat).map(cast).join("")}</div>
        <small>${tr`This only changes her looks. Which model answers is shown in the chat.`}</small>`;
        const [walks,sound,size]=rest.querySelectorAll("input"),feel=rest.querySelector("[data-set=feel]");
        walks.checked=mine.walks;sound.checked=mine.sound;size.value=mine.size;
        feel.onchange=()=>{mine.feel=feel.value;keep("feel");};
        sound.onchange=()=>{mine.sound=sound.checked;keep("sound");if(mine.sound)tick();};
        walks.onchange=()=>{mine.walks=walks.checked;keep("walks");if(!mine.walks)stop();};
        acting.listed("walk").then(some=>{walks.parentElement.hidden=!some;});
        size.oninput=()=>{mine.size=Number(size.value);paint();};
        size.onchange=()=>keep("size");
        bind(rest);
        return rest;
      }));
      const sync=()=>{box.querySelector(".hp-cast").hidden=!mine.on;};
      bind(box);
      box.querySelector("[data-set=where]").onchange=({target:{value}})=>{
        mine.on=value!=="none";keep("on");
        if(mine.on){mine.chats=value==="all"?"on":"off";keep("chats");}
        sync();paint();switched();
      };
      sync();
      return box;
    }};
}
