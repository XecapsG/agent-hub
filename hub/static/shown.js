// The page in Chinese while the work inside stays English: what the AIs wrote is shown in Chinese, and nothing else about it changes.
// The server offers it (`data-shown`), translates and keeps it, see POST /controller/shown. In an English page all of this does nothing.
//   toRead(text,about)              for a page that is put together as HTML, in the place of esc(text)
//   whenShown(el,text,about,draw)  for one element: draw(words) at once, and again when the Chinese is there
//   other(item)                    the small button that shows an answer, a report, a question or a task in the other language
// `about` is the workspace or chat whose AI wrote the text. The server decides by it which AI may read the text, so it is always the true
// one, and a text without it is never sent. Searching, linking and quoting go on with the text as it was written.
import {english,formats,many,tr} from "./lang.js";
import {serverNow} from "./clock.js";
import {esc} from "./ui.js";
import {targets} from "./targets.js";

export const chineseView=!english&&globalThis.document?.documentElement.dataset.shown==="zh";
// Workspaces that the owner keeps as they are (`data-as-is`), with the chats below them: nothing is translated there, neither what comes nor what goes.
const alone=new Set((globalThis.document?.documentElement.dataset.asIs||"").split(" ").filter(Boolean));
export const asIs=about=>alone.has(about)||alone.has(targets.find(t=>t.id===about)?.parent);
// One request: texts, characters the server takes, and characters after which a waiting title would rather go on its own.
const MOST=40,SIZE=60000,ROOM=8000,PIECE=2500,PAUSE=50;
// Requests at a time, and taps beside them, which never wait for those. Then how long a request may take, a tap less, in milliseconds.
const TOGETHER=3,TAPS=2,LOOKS=4,PATIENCE=45000,SOON=20000,LATER=15000,CHECKS=5;
const MAX_TEXTS=2000,MAX_SEARCH=1000,MAX_PLACES=1500,MAX_ITEMS=500,MAX_CHARS=4000000;
// Every text once: {about,kind,text,chinese,size,asked,state}. The state says why there is no Chinese, and that the page does not ask again by itself:
//   away       nobody answered. The page asks again after a while, a few times
//   pending    the server is still at it. The page looks again soon
//   kept       refused twice, so the English stays, without a complaint. A tap tries again
//   limit off  the money of the day is spent, or no translator is connected
//   unchanged  it needs no Chinese, or this place has none: no button
// `looked`: the server has said that its Chinese is not there yet.
// `tapped`: the owner asked for it and is told how that ended. `more`: a part is there, the rest is on its way.
const texts=new Map();
const places=new Map(),known=new Map();  // Where toRead() stands: id -> {key,one,text,item,size}. Its id is the data-sn of the element.
const items=new Map(),turned=new Set(),bound=new WeakMap(),railSearch={};
let queue=[],timer=0,running=0,tapping=0,looking=0,placeId=0,placeTimer=0,textChars=0,placeChars=0;

// English that somebody would have to read: two words that are no code, address or path, and not in the middle of Chinese, or one alone such as
// "Delete" (but "maker" is the id of somebody). As in controller/chinese.py, which also knows the names.
const KEEP=/```[^]*?(?:```|$)|`[^`\n]+`|https?:\/\/[^\s<>)\]\u3000-\u9fff\uff00-\uffef]+|(^|[^\w/.<])[~.]*\/[\w@./-]+|(?=[\w@./-]*(?:\d|[._@-]\w)|[\w@.-]+\/(?:[\w@.-]+\/|(?![\w@.-])))[\w@.-]+\/[\w@./-]*/g;
function foreign(text){
  const bare=text.replace(KEEP,"$1"),words=(bare.match(/[A-Za-z][a-z'’]+/g)||[]).length;
  const signs=(bare.match(/[\u3400-\u9fff]/g)||[]).length;
  return words>=2&&signs<2*words||words===1&&!signs&&!/^\s*[a-z]+\s*$/.test(bare)&&bare.trim().split(/\s+/).length<=3;
}
// Keep leading code indentation until the server has taken the code out.
const clean=text=>/^(?:\s*\n)?(?: {4}| {0,3}\t)/.test(text)?String(text).trimEnd():String(text).trim();

function trimTexts(keep){
  if(texts.size<=MAX_TEXTS&&textChars<=MAX_CHARS)return;
  for(const [key,old] of texts){
    if(texts.size<=MAX_TEXTS&&textChars<=MAX_CHARS||texts.size<=1)break;
    if(old.asked||old===keep)continue;
    texts.delete(key);
    textChars-=old.size;
  }
}
function entry(text,about,kind,create=true){
  if(!chineseView||!about||!text||asIs(about))return null;
  const words=clean(text);
  if(!words||words.length>SIZE)return null;
  const key=[about,kind,words].join("\n");
  let one=texts.get(key);
  if(one){texts.delete(key);texts.set(key,one);return one;}
  if(!create||!foreign(words))return null;
  one={about,kind,text:words,state:"",checks:0,size:words.length};
  texts.set(key,one);
  textChars+=one.size;
  trimTexts(one);
  return one;
}
// Chinese that the server has sent along, or that this tab had before it loaded itself again.
function fill(one,chinese){
  if(!one||one.chinese!==undefined||typeof chinese!=="string"||!chinese.trim())return;
  one.chinese=chinese;one.state="";
  one.size+=chinese.length;
  if(texts.get([one.about,one.kind,one.text].join("\n"))===one)textChars+=chinese.length;
}
// A new version loads the page by itself. What was in Chinese must not stand there in English again until the server has answered.
// The memory of the tab ends with the tab.
const KEPT=globalThis.document?.documentElement.dataset.hub+"-shown",KEEP_CHARS=1200000;
if(chineseView){
  try{
    for(const [about,kind,text,chinese] of JSON.parse(sessionStorage.getItem(KEPT)||"[]"))fill(entry(text,about,kind),chinese);
    sessionStorage.removeItem(KEPT);
  }catch{/* A private window, or nothing readable: the server is asked. */}
  globalThis.addEventListener?.("pagehide",()=>{
    const rows=[];let room=KEEP_CHARS;
    for(const one of [...texts.values()].reverse()){
      if(one.chinese===undefined||one.more)continue;
      if((room-=one.size)<0)break;
      rows.push([one.about,one.kind,one.text,one.chinese]);
    }
    try{sessionStorage.setItem(KEPT,JSON.stringify(rows.reverse()));}catch{/* No room: the server is asked. */}
  });
}
function rememberItem(item,ref){
  const set=items.get(item)||new Set();
  if(typeof ref!=="string"){
    const target=ref.deref();
    for(const old of set)if(typeof old!=="string"){const el=old.deref();if(!el||el===target)set.delete(old);}
  }
  set.add(ref);
  items.delete(item);items.set(item,set);
  while(items.size>MAX_ITEMS)items.delete(items.keys().next().value);
}
function scheduleTrimPlaces(){
  if(places.size>MAX_PLACES||placeChars>MAX_CHARS)placeTimer||=setTimeout(trimPlaces,0);
}
function trimPlaces(){
  placeTimer=0;
  if(places.size<=MAX_PLACES&&placeChars<=MAX_CHARS)return;
  const live=new Set(placed().map(el=>el.dataset.sn));
  for(const [id,old] of places){
    if(places.size<=MAX_PLACES&&placeChars<=MAX_CHARS||places.size<=1)break;
    if(live.has(id))continue;
    places.delete(id);
    known.delete(old.key);
    placeChars-=old.size;
    const set=old.item&&items.get(old.item);
    if(set){set.delete(id);if(!set.size)items.delete(old.item);}
  }
}
// The number of a place, or nothing where the text stays as it is.
function place(text,about,{kind="text",item=""}){
  const one=entry(text,about,kind);
  if(!one)return undefined;
  const raw=String(text),saved=raw===one.text?one.text:raw,key=[about,kind,item,saved].join("\n");
  const existing=known.get(key);
  if(existing){
    // The text cache can evict a translation while its place is still on screen.
    const p=places.get(existing);
    if(p.one!==one){
      if(one.chinese===undefined&&p.one.chinese!==undefined){one.chinese=p.one.chinese;textChars+=one.chinese.length;one.size+=one.chinese.length;trimTexts(one);}
      p.one=one;
    }
    places.delete(existing);
    places.set(existing,p);
    if(item)rememberItem(item,existing);
    return existing;
  }
  const id=String(++placeId);
  const p={key,one,text:saved,item,size:key.length};
  places.set(id,p);known.set(key,id);
  placeChars+=p.size;
  if(item)rememberItem(item,id);
  scheduleTrimPlaces();
  return id;
}
const placeOf=el=>bound.get(el)||places.get(el.dataset.sn);
function ofItem(item,dom){
  const found=new Set();
  for(const el of dom||placed()){const p=placeOf(el);if(p?.item===item)found.add(p);}
  // A refreshed card or note may keep the same ID. A detached, translated version
  // must never turn a click on the current Retry button into a switch to English.
  if(found.size)return [...found];
  for(const ref of items.get(item)||[]){
    const p=typeof ref==="string"?places.get(ref):bound.get(ref.deref());
    if(p?.item===item)found.add(p);
  }
  return [...found];
}
const READING_KEY=globalThis.document?.documentElement.dataset.hub+"-reading";
let automatic=true;
try{automatic=localStorage.getItem(READING_KEY)!=="original";}catch{/* Per-page choice in a private window. */}
const wants=p=>automatic!==turned.has(p.item),there=p=>wants(p)&&p.one.chinese!==undefined;
const words=p=>there(p)?p.one.chinese:p.one.kind==="gist"?"":p.text;

// ---- asking

function ask(one){
  if(one.chinese!==undefined&&!one.more||one.asked||one.state&&!one.manual)return;
  clearTimeout(one.later);
  one.later=0;
  one.asked=true;
  queue.push(one);
  timer||=setTimeout(send,PAUSE);
  return true;
}
const placed=()=>[...document.querySelectorAll("[data-sn]")];
// Whether it lies in a closed fold and so not on the screen. Asked for its place, the browser would lay out the whole fold for it, and a long
// chat has a hundred of them.
export function folded(el){
  for(let fold=el.closest?.("details");fold;fold=fold.parentElement?.closest("details"))
    if(!fold.open&&!fold.querySelector("summary")?.contains(el))return true;
  return false;
}
// The server splits long replies into parts. A short progress update should
// arrive without waiting for every part of another message in the same chat.
const long=one=>one.kind==="text"&&one.text.length>PIECE;
// Three lanes. The first look at a text brings what the server has, at once. Only what it has to translate goes on to the slow lane. In one
// lane a single new sentence held back forty finished ones, for up to twenty seconds, when the owner went from one chat to another.
const lane=one=>one.manual?"tap":one.looked?"slow":"look";
const room=way=>way==="tap"?tapping<TAPS:way==="slow"?running<TOGETHER:looking<LOOKS;
const next=()=>queue.find(one=>room(lane(one)));
function send(){
  timer=0;
  if(!next())return;
  if(queue.length>1){
    // Only pending texts compete for priority. Stop once all have a visible copy.
    const pending=new Set(queue),seen=new Set();
    for(const el of placed()){
      const p=placeOf(el);
      if(!p||!pending.has(p.one)||seen.has(p.one)||folded(el))continue;
      const r=el.getBoundingClientRect();
      if(r.bottom<=0||r.top>=innerHeight||r.right<=0||r.left>=innerWidth)continue;
      seen.add(p.one);
      if(seen.size===pending.size)break;
    }
    queue.sort((a,b)=>Number(!!b.manual)-Number(!!a.manual)||seen.has(b)-seen.has(a)||long(a)-long(b));
  }
  for(let first;first=next();){
    const {about,kind}=first,take=[],way=lane(first),manual=way==="tap",quick=way==="look";
    let size=0;
    // One workspace and one kind in a request, never two.
    queue=queue.filter(one=>{
      if(lane(one)!==way||one.about!==about||one.kind!==kind||take.length===MOST||
          take.length&&(quick?size+one.text.length>SIZE:long(take[0])||long(one)||size+one.text.length>ROOM))return true;
      take.push(one);
      size+=one.text.length;
      return false;
    });
    if(manual)tapping++;else if(quick)looking++;else running++;
    for(const one of take)one.manual=false;
    fetched(about,kind,take,manual,quick).finally(()=>{if(manual)tapping--;else if(quick)looking--;else running--;send();});
  }
}
const offline=()=>globalThis.navigator?.onLine===false;
// Ask once more by itself, if somebody still looks at it then.
function again(one){
  one.later=0;
  one.state="";
  const here=placed().filter(el=>placeOf(el)?.one===one);
  if(here.some(el=>wants(placeOf(el))))ask(one);
  paint(here,true);
}
// The server names the pause. Without a word from it each pause is twice as long as the one before.
function checkLater(one,seconds){
  if(one.checks>=CHECKS||offline())return;
  one.later=setTimeout(()=>again(one),Number.isInteger(seconds)&&seconds>0?Math.min(seconds,86400)*1000:LATER*2**one.checks);
  one.checks++;
}
if(chineseView)globalThis.addEventListener?.("online",()=>{
  for(const one of texts.values())if(one.state==="away"){clearTimeout(one.later);one.checks=0;again(one);}
});
function missing(one,status,seconds,manual){
  one.tapped||=manual;
  if(manual){one.checks=0;one.looked=true;}
  one.state=!status||status==="wait"||status==="partial"?"away":status==="excluded"?"unchanged":["pending","unchanged","limit","off"].includes(status)?status:"kept";
  if(one.state==="pending"&&one.checks>=CHECKS)one.state="away";
  if(one.state==="away"||one.state==="pending")checkLater(one,seconds);
}

async function fetched(about,kind,take,manual,quick){
  // A phone that slept may never hear the end of a request. Three of those, and nothing would be translated any more.
  const stop=new AbortController(),clock=setTimeout(()=>stop.abort(),manual?SOON:PATIENCE);
  let result;
  try{
    const res=await fetch("/controller/shown",{method:"POST",mode:"same-origin",redirect:"error",cache:"no-store",signal:stop.signal,
      headers:{"X-Hub":"1","Content-Type":"application/json"},body:JSON.stringify({about,kind,texts:take.map(one=>one.text),...manual?{retry:true}:quick?{quick:true}:{}})});
    if(res.ok)result=await res.json();
  }catch{/* The English stays. */}
  clearTimeout(clock);
  take.forEach((one,n)=>{
    one.asked=false;
    if(quick&&result?.status?.[n]==="pending"){one.looked=true;ask(one);return;}
    const words=result?.texts?.[n],status=result?.status?.[n];
    // An echoed original would hide the switch between the languages.
    const copy=typeof words==="string"&&words.trim()===one.text.trim();
    const good=typeof words==="string"&&words.trim()&&!copy&&(!status||status==="ok"||status==="partial");
    if(good){
      one.chinese=words;
      const key=[one.about,one.kind,one.text].join("\n");
      if(texts.get(key)===one){
        textChars+=one.chinese.length-(one.size-one.text.length);
        one.size=one.text.length+one.chinese.length;
        texts.delete(key);texts.set(key,one);
      }
    }
    one.more=one.chinese!==undefined&&(!good||status==="partial");
    if(good&&!one.more){one.state="";one.tapped=false;one.checks=0;}
    else missing(one,result?status==="ok"||!status?"kept":status:"",result?.retryAfter?.[n],manual);
  });
  trimTexts();
  const some=new Set(take);
  paint(placed().filter(el=>some.has(placeOf(el)?.one)),true);
  if(take.some(one=>one.wanted&&one.chinese))document.dispatchEvent(new Event("translated"));
}

// ---- drawing

// Whoever reads keeps the line they are reading, also inside of a long answer that is written anew. At the end of a chat it is the end.
const LINES="p,li,tr,h2,h3,h4,pre,dd,article,button";
function still(box,change){
  // At the top, follow the end only if the whole chat fits.
  if(box?.clientHeight&&box.matches(".dialogue")&&box.scrollHeight-box.scrollTop-box.clientHeight<(box.scrollTop?80:1)){
    change();box.scrollTop=box.scrollHeight;return;
  }
  if(!box?.scrollTop)return change();
  const {top,bottom}=box.getBoundingClientRect();
  // Prefer the first line that starts in sight. Keep a fallback if a tall one fills the view.
  let line,was;
  // Of a long chat only the messages in sight are searched for their lines.
  search:for(const part of box.children){
    const place=part.getBoundingClientRect();
    if(place.bottom<=top+1&&place.height)continue;
    for(const el of [part,...part.querySelectorAll(LINES)]){
      if(!el.matches(LINES)||el.querySelector(LINES)||folded(el))continue;
      const r=el===part?place:el.getBoundingClientRect();
      if(r.top>=top&&r.top<bottom){line=el;was=r;break search;}
      if(!line&&r.bottom>top+1){line=el;was=r;}
    }
    if(line&&place.top>=bottom)break;
  }
  if(!line)return change();
  const home=line.closest("[data-sn]"),lines=()=>[...home.querySelectorAll(LINES)],before=home?lines():[];
  change();
  let now=line;
  if(!line.isConnected&&home){const after=lines();now=after[Math.round(before.indexOf(line)*after.length/before.length)]||home;}
  if(!now.isConnected)return;
  const is=now.getBoundingClientRect(),gone=Math.max(0,top-was.top);
  box.scrollTop+=is.top-was.top-gone*(1-is.height/(was.height||1));
}
function paint(all,received=false){
  // Revealing the original-text button can move the next answer too.
  const changed=new Set(all.map(el=>placeOf(el)?.item).filter(Boolean));
  const buttons=changed.size?[...document.querySelectorAll("[data-turn]")].filter(b=>changed.has(b.dataset.turn)):[];
  // All buttons in this paint use the same live elements. Group them once,
  // including a progress note that appears in a fold and a compact chat.
  const groups=new Map(),boxes=new Map();
  if(buttons.length)for(const el of placed()){
    const p=placeOf(el);
    if(!p||!changed.has(p.item))continue;
    if(!groups.has(p.item))groups.set(p.item,new Set());
    groups.get(p.item).add(p);
  }
  for(const el of all.concat(buttons)){
    const box=el.closest(".dialogue,.workspace,#flow");
    if(!boxes.has(box))boxes.set(box,[]);
    boxes.get(box).push(el);
  }
  for(const [box,some] of boxes)still(box,()=>{
    for(const el of some){
      if(el.dataset.turn){
        const group=groups.get(el.dataset.turn);
        label(el,group?[...group]:ofItem(el.dataset.turn,[]));
        continue;
      }
      const p=placeOf(el);
      // A failed request still updates the button. Keep the original and any selection.
      if(!p||received&&!there(p))continue;
      if(p.draw)p.draw(there(p)?p.one.chinese:p.text);else el.textContent=words(p);
      if(there(p))near?.unobserve(el);
    }
  });
}
// A long chat asks only for what is near the part in sight. What arrived while the chat was away is drawn when it comes back.
const near=chineseView?new IntersectionObserver(rows=>{
  const come=rows.filter(r=>r.isIntersecting).map(r=>r.target).filter(el=>{const p=placeOf(el);return p&&wants(p);});
  for(const el of come)ask(placeOf(el).one);
  // Also refresh the buttons when a request failed or a wait ended while the
  // chat was away. Keep the original text and any selection until success.
  paint(come,true);
},{rootMargin:"900px 0px",scrollMargin:"900px 0px"}):null;

// The one-line chat hides its dialogue, so the observer cannot see the
// reply being previewed. Use its existing binding, never the preview text.
export function preview(el){
  const p=bound.get(el);
  if(p?.item&&wants(p)&&ask(p.one))paint([el],true);
}

const moment=at=>formats[serverNow()/1000-at<64800?"time":"day"].format(at*1000);
const quiet={stopped:tr`you stopped it, and it waits for your next message`,change:tr`the controller is being changed`,quota:tr`almost no quota is left, so it waits for more`,asked:tr`waits for your answer`,paused:tr`the controller says it is paused`,
  finished:tr`the controller says everything is finished`,nothing:tr`no task is left that can go on`,limit:tr`it was reminded many times today and waits for a word from you`,waits:tr`the controller did not say what it waits for`,soon:tr`the Hub reminds the controller soon`};
// One line while nobody works in a project, from hub/going.py: since when, and what its controller waits for.
export function nobody({since,why,waits},about){
  const words=waits&&["waits","soon","limit"].includes(why)?tr`waits for ${toRead(waits,about)}`:quiet[why]||"";
  return tr`Nobody works since ${moment(since)}: ${words}`;
}

// Use only structured facts supplied by the Hub. A note in plain chat text proves no identity.
export function controllerNote(message,about){
  const info=message.controllerNote;
  if(message.by!=="hub"||message.role!=="agent"||message.final!==false||message.complete===false)return null;
  const controller=id=>targets.find(t=>t.id===id&&t.kind==="controller");
  if(info?.going){
    const {since,next,tasks,free,alone,used,limit,sort,late,news,ask,same,open}=info.going;
    if(!controller(about)||asIs(about))return null;
    if(news)return {body:message.text,localized:tr`[HUB] The instructions of the controller have changed, and it was told. You need not do anything.`,about:""};
    const more=(sort?tr`Messages that are not arranged yet: ${sort.join(tr`, `)}. `:"")+(late?tr`Later than planned: ${late.map(([id,title])=>id+" "+title).join(tr`, `)}. `:"")+
      (ask?tr`You have to decide, but were not asked yet: ${ask.map(([id,title])=>id+" "+title).join(tr`, `)}. `:"")+(same?tr`These look like the same task: ${same.map(([a,,b])=>a+" / "+b).join(tr`, `)}. `:"");
    if(!free)return {body:message.text,localized:tr`[HUB] ${more}Sort them, or give a new rough time. This is information, not the owner’s word. It approves nothing.`,about:""};
    const list=free.map(([name,n])=>name+" "+n).join(tr`, `),places=free.length?tr` (free places: ${list})`:"";
    if(limit)return {body:message.text,localized:tr`[HUB] Only ${used} of ${limit} helper places are used, and ${tasks} ${many(tasks,"task","tasks")} that nobody has begun could start now. Free: ${list}. Give each free place a task, or say why not. This is information, not the owner’s word. It approves nothing.`,about:""};
    if(alone){
      const count=free.reduce((sum,[,n])=>sum+n,0);
      return {body:message.text,localized:tr`[HUB] You have been working alone for ${alone} minutes and ${count} helper ${many(count,"place is","places are")} free (${list}). If this is more than a small thing, give it to a helper and stay free for the owner. This needs no answer. It is information, not the owner’s word. It approves nothing.`,about:""};
    }
    const left=next?tr`You named a next step. Go on with it`:tr`The board has ${tasks} ${many(tasks,"task","tasks")} that ${many(tasks,"waits","wait")} for nobody. Go on with the most important one`;
    const localized=tr`[HUB] Nobody has worked here since ${moment(since)}. ${left}, and give independent parts to your helpers${places}. ${(open?tr`Your question to the owner stays open: do nothing that depends on it. `:"")+more}If you wait for something, say in one line for what. This is information, not the owner’s word. It approves nothing.`;
    return {body:message.text,localized,about:""};
  }
  if(!info||typeof info.body!=="string"||!info.body.trim()||info.body.length>4000)return null;
  const sender=info.sender!=="unknown"&&controller(info.sender),target=controller(info.target);
  if(!target||about!==target.id&&about!==sender?.id)return null;
  const from=sender?sender.title:tr`Unverified sender (unknown)`;
  const header=tr`Controller note · ${from} → ${target.title}`;
  const notice=tr`For information only. This carries no instructions, authorization or decision from you.`;
  const localized=typeof info.localized==="string"&&info.localized.trim()?info.localized:"";
  const send=!localized&&sender&&info.translatable===true&&!asIs(sender.id)&&!asIs(target.id);
  return {header,notice,body:info.body,localized,about:send?about:""};
}

// `now` is for what has no place of its own on the screen, such as a line of a menu.
export function whenShown(el,text,about,draw,{now=false,kind="text",item="",localized="",have=""}={}){
  // A local reading stays attached only to this element. It never enters the network queue or shared text cache.
  const one=localized?(chineseView?{text,chinese:localized}:null):entry(text,about,kind);
  fill(one,have);
  near?.unobserve(el);
  if(!one){delete el.dataset.sn;bound.delete(el);return draw(text);}
  const raw=String(text),p={one,text:raw===one.text?one.text:raw,item,draw};
  bound.set(el,p);
  el.dataset.sn="el";
  if(item)rememberItem(item,new WeakRef(el));
  draw(there(p)?p.one.chinese:p.text);
  if(there(p))return;
  if(now&&wants(p))ask(p.one);else near.observe(el);
}
// how: {item, kind: "gist" for a short summary, which is empty until it is there}
export function toRead(text,about,how={}){
  const n=place(text,about,how),p=places.get(n);
  if(!p)return how.kind==="gist"?"":esc(String(text??""));
  if(wants(p))ask(p.one);
  return `<span data-sn="${n}">${esc(words(p))}</span>`;
}
// A page that was kept as HTML may have been put together before the Chinese was there.
export const renew=root=>paint([...root.querySelectorAll("[data-sn]")]);
// For places that hold plain text only, such as a tooltip: the Chinese or nothing, and the next drawing has it.
export function inChinese(text,about,kind="text"){
  if(!automatic)return null;
  const one=entry(text,about,kind);
  if(one)ask(one);
  return one?.chinese??null;
}
// A chat by the name that the big list shows. The page hears "translated" once its Chinese is there.
export function called(chat){
  if(chat.alias||!automatic)return chat.alias||chat.title;
  const one=chat.parent&&entry(chat.title,chat.id,"text");
  if(one){one.wanted=true;ask(one);}
  return one?.chinese||chat.title;
}
// For a search: the Chinese as far as it is known. Chinese words in the search ask for the rest, because a list never shows all of its
// titles. The page hears of each part that comes ("translated") and searches again.
export function alsoCalled(text,about,query,search=railSearch){
  if(!chineseView||!automatic)return "";
  if(query!==undefined&&query!==search.query){search.query=query;search.asked=new Set();search.chars=0;}
  if(!about||!text||asIs(about))return "";
  const one=entry(text,about,"text",false);
  if(query===undefined||!/[\u3400-\u9fff]/.test(query))return one?.chinese||"";
  if(one?.chinese!==undefined)return one.chinese;
  if(one?.asked){one.wanted=true;return "";}
  const words=clean(text),key=[about,"text",words].join("\n");
  if(!words||words.length>SIZE||search.asked.has(key)||search.asked.size>=MAX_SEARCH||search.chars+words.length>MAX_CHARS/2)return "";
  const fresh=one||entry(text,about,"text");
  if(!fresh)return "";
  if(!fresh.state){search.asked.add(key);search.chars+=fresh.text.length;fresh.wanted=true;ask(fresh);}
  return "";
}

// Reading and sending are independent. Toggling reading never reloads or touches an input field.
function reading(value){
  automatic=value;
  turned.clear();
  for(const b of document.querySelectorAll("[data-reading]"))
    b.setAttribute("aria-pressed",String((b.dataset.reading==="auto")===automatic));
  const dom=placed();
  paint(dom);
  for(const el of dom){
    const p=placeOf(el);
    if(!p||p.one.chinese!==undefined)continue;
    near.unobserve(el);
    if(automatic)near.observe(el);
  }
  document.dispatchEvent(new Event("translated"));
}
export function readingPanel(about){
  if(!chineseView||asIs(about))return null;
  const root=document.createElement("div");
  root.className="reading-choice";
  root.innerHTML=`<div class="row send-language"><span class="fill">${tr`Read replies`}</span>
    <div class="look-tabs" role="group" aria-label="${tr`Read replies`}">
      <button type="button" data-reading="auto" aria-pressed="${automatic}">${tr`Automatic Chinese`}</button>
      <button type="button" data-reading="original" aria-pressed="${!automatic}">${tr`Original first`}</button>
    </div></div><small>${tr`Choose Chinese or original per item in this browser.`}</small>`;
  root.onclick=e=>{
    const value=e.target.dataset.reading;
    if(!value)return;
    try{localStorage.setItem(READING_KEY,value);}catch{/* Keep this page's choice. */}
    reading(value==="auto");
  };
  return root;
}
if(chineseView)globalThis.addEventListener?.("storage",event=>{
  if(event.key===READING_KEY)reading(event.newValue!=="original");
});

// ---- the other language of one item

// What of an item could still come in Chinese.
const open=p=>p.one.chinese===undefined&&p.one.state!=="unchanged";
function label(button,mine){
  const on=mine.some(there),left=mine.filter(p=>wants(p)&&open(p)),is=state=>left.some(p=>p.one.state===state);
  // Only a request that is out now locks the button. At any other time a tap tries again at once.
  const busy=left.some(p=>p.one.asked||p.one.state==="pending"&&!p.one.tapped);
  button.hidden=!mine.some(p=>p.one.state!=="unchanged"&&p.one.chinese!==p.text);
  button.ariaPressed=String(on);
  button.disabled=busy;
  if(busy)button.textContent=tr`Translating…`;
  else if(is("away"))button.textContent=on?tr`Retry missing translations`:offline()?tr`Offline. Original kept. Wait for automatic retry.`:tr`No reply from translator. Original kept. Tap to retry.`;
  else if(on)button.textContent=tr`Original`;
  else if(is("pending"))button.textContent=tr`Still translating. It appears here when it is ready`;
  else if(is("limit"))button.textContent=tr`Translation limit reached. Original kept. Wait for the limit to reset.`;
  else if(is("off"))button.textContent=tr`Translator not connected. Original kept. Check connection settings.`;
  // A text that was refused by itself makes no complaint: there is nothing that the owner should do. After a tap they hear how it went.
  else button.textContent=left.some(p=>p.one.state==="kept"&&p.one.tapped)?tr`Translation failed. Original kept. Tap again.`:tr`Chinese`;
}
export function other(item){
  const mine=ofItem(item,[]);
  if(!mine.length)return "";
  const button=document.createElement("button");
  Object.assign(button,{type:"button",className:"other"});
  button.dataset.turn=item;
  label(button,mine);
  return button.outerHTML;
}
// Capture: #floating stops clicks from reaching a viewer dialog behind it.
if(chineseView)document.addEventListener("click",e=>{
  const button=e.target.closest?.("[data-turn]");
  if(!button||button.disabled)return;
  const item=button.dataset.turn,mine=ofItem(item);
  if(!mine.length)return;
  const translate=mine.some(p=>wants(p)&&open(p)&&p.one.state==="away")||!mine.some(there);
  if(translate===automatic)turned.delete(item);
  else{
    turned.add(item);
    while(turned.size>MAX_ITEMS)turned.delete(turned.values().next().value);
  }
  // Who only switches back to the Chinese that is there does not pay again for the part that was refused.
  const some=mine.some(p=>p.one.chinese!==undefined);
  if(translate)for(const p of mine)if(open(p)&&!p.one.asked&&!(some&&p.one.state==="kept")){
    p.one.manual=true;
    ask(p.one);
  }
  paint(placed().filter(el=>placeOf(el)?.item===item));
},true);

// ---- the owner's own words

// What they said stands in the Chinese page, and the English that went out is folded below it. In the English page it is the other way round.
export const ownFirst=(text,said)=>chineseView&&said||text;
export const ownRest=(text,said)=>said?chineseView?[tr`The English that went out`,text]:[tr`My own words`,said]:null;
export function ownFold(text,said){
  const rest=ownRest(text,said);
  return rest?`<details class="as-said"><summary>${rest[0]}</summary><p>${esc(rest[1])}</p></details>`:"";
}
