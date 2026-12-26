// The page in Chinese while the work inside stays English: what the AIs wrote is shown in Chinese, and nothing else about it changes.
// The server offers it (`data-shown`), translates and keeps it, see POST /controller/shown. In an English page all of this does nothing.
//   toRead(text,about)              for a page that is put together as HTML, in the place of esc(text)
//   whenShown(el,text,about,draw)  for one element: draw(words) at once, and again when the Chinese is there
//   other(item)                    the small button that shows an answer, a report, a question or a task in the other language
// `about` is the workspace or chat whose AI wrote the text. The server decides by it which AI may read the text, so it is always the true
// one, and a text without it is never sent. Searching, linking and quoting go on with the text as it was written.
import {english,tr} from "./lang.js";
import {esc} from "./ui.js";
import {targets} from "./targets.js";

export const chineseView=!english&&globalThis.document?.documentElement.dataset.shown==="zh";
// Workspaces that the owner keeps as they are (`data-as-is`), with the chats below them: nothing is translated there, neither what comes nor what goes.
const alone=new Set((globalThis.document?.documentElement.dataset.asIs||"").split(" ").filter(Boolean));
export const asIs=about=>alone.has(about)||alone.has(targets.find(t=>t.id===about)?.parent);
// One request: texts, characters the server takes, and characters after which a waiting title would rather go on its own.
const MOST=40,SIZE=60000,ROOM=8000,PAUSE=50,TOGETHER=3,TRIES=2,LATER=15000;
const MAX_TEXTS=2000,MAX_SEARCH=1000,MAX_PLACES=1500,MAX_ITEMS=500,MAX_CHARS=4000000;
const texts=new Map();   // Every text once: {about,kind,text,chinese,asked,fails,size}.
const places=new Map(),known=new Map();  // Where toRead() stands: id -> {key,one,text,item,cut,base,size}. Its id is the data-sn of the element.
const items=new Map(),turned=new Set(),bound=new WeakMap(),railSearch={};
let queue=[],timer=0,running=0,placeId=0,placeTimer=0,textChars=0,placeChars=0;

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
const short=(text,cut)=>cut&&text.length>cut?text.slice(0,cut)+"…":text;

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
  one={about,kind,text:words,fails:0,size:words.length};
  texts.set(key,one);
  textChars+=one.size;
  trimTexts(one);
  return one;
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
function place(text,about,{kind="text",item="",cut=0,base=true}){
  const one=entry(text,about,kind);
  if(!one)return undefined;
  const raw=String(text),saved=raw===one.text?one.text:raw,key=[about,kind,item,cut,base,saved].join("\n");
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
  const p={key,one,text:saved,item,cut,base,size:key.length};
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
  for(const ref of items.get(item)||[]){
    const p=typeof ref==="string"?places.get(ref):bound.get(ref.deref());
    if(p?.item===item)found.add(p);
  }
  return [...found];
}
// `base`: whether this place shows Chinese by itself. The button turns it round.
const wants=p=>p.base!==turned.has(p.item),there=p=>wants(p)&&p.one.chinese!==undefined;
const words=p=>short(there(p)?p.one.chinese:p.one.kind==="gist"?"":p.text,p.cut);

// ---- asking

function ask(one){
  if(one.chinese!==undefined||one.asked||one.later||one.fails>=TRIES)return;
  one.asked=true;
  queue.push(one);
  timer||=setTimeout(send,PAUSE);
}
const placed=()=>[...document.querySelectorAll("[data-sn]")];
function send(){
  timer=0;
  if(!queue.length||running>=TOGETHER)return;
  const seen=new Set(placed().filter(el=>{const r=el.getBoundingClientRect();return r.bottom>0&&r.top<innerHeight&&r.right>0&&r.left<innerWidth;}).map(el=>placeOf(el)?.one).filter(Boolean));
  queue.sort((a,b)=>seen.has(b)-seen.has(a));
  while(running<TOGETHER&&queue.length){
    const [{about,kind}]=queue,take=[];
    let size=0;
    // One workspace and one kind in a request, never two.
    queue=queue.filter(one=>{
      if(one.about!==about||one.kind!==kind||take.length===MOST||take.length&&size+one.text.length>ROOM)return true;
      take.push(one);
      size+=one.text.length;
      return false;
    });
    running++;
    fetched(about,kind,take).finally(()=>{running--;send();});
  }
}
async function fetched(about,kind,take){
  let got=[];
  try{
    const res=await fetch("/controller/shown",{method:"POST",mode:"same-origin",redirect:"error",cache:"no-store",signal:AbortSignal.timeout?.(120000),
      headers:{"X-Hub":"1","Content-Type":"application/json"},body:JSON.stringify({about,kind,texts:take.map(one=>one.text)})});
    if(res.ok)got=(await res.json()).texts;
  }catch{/* The English stays. */}
  take.forEach((one,n)=>{
    one.asked=false;
    if(got?.[n]&&typeof got[n]==="string"){
      one.chinese=got[n];
      const key=[one.about,one.kind,one.text].join("\n");
      if(texts.get(key)===one){
        textChars+=one.chinese.length-(one.size-one.text.length);
        one.size=one.text.length+one.chinese.length;
        texts.delete(key);texts.set(key,one);
      }
    }else if(++one.fails<TRIES){one.later=true;setTimeout(()=>{one.later=false;ask(one);},LATER);}  // Drawing the page again is no reason to hurry.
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
  const {top,bottom}=box.getBoundingClientRect(),all=[...box.querySelectorAll(LINES)].filter(n=>!n.querySelector(LINES)).map(n=>[n,n.getBoundingClientRect()]);
  // The first one that begins in sight, or a long one that fills the sight.
  const [line,was]=all.find(([,r])=>r.top>=top&&r.top<bottom)||all.find(([,r])=>r.bottom>top+1)||[];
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
  const dom=buttons.length?placed():[],boxes=new Map();
  for(const el of all.concat(buttons)){
    const box=el.closest(".dialogue,.workspace,#flow");
    if(!boxes.has(box))boxes.set(box,[]);
    boxes.get(box).push(el);
  }
  for(const [box,some] of boxes)still(box,()=>{
    for(const el of some){
      if(el.dataset.turn){label(el,ofItem(el.dataset.turn,dom));continue;}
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
  paint(come.filter(el=>there(placeOf(el))));
  for(const el of come)ask(placeOf(el).one);
},{rootMargin:"900px 0px",scrollMargin:"900px 0px"}):null;

// `now` is for what has no place of its own on the screen, such as a line of a menu.
export function whenShown(el,text,about,draw,{now=false,kind="text",item="",cut=0,base=true}={}){
  const one=entry(text,about,kind);
  near?.unobserve(el);
  if(!one){delete el.dataset.sn;bound.delete(el);return draw(text);}
  const raw=String(text),p={one,text:raw===one.text?one.text:raw,item,cut,base,draw};
  bound.set(el,p);
  el.dataset.sn="el";
  if(item)rememberItem(item,new WeakRef(el));
  draw(there(p)?p.one.chinese:p.text);
  if(there(p))return;
  if(now)ask(p.one);else near.observe(el);
}
// how: {item, cut: only so many characters, kind: "gist" for a short summary, which is empty until it is there}
export function toRead(text,about,how={}){
  const n=place(text,about,how),p=places.get(n);
  if(!p)return how.kind==="gist"?"":esc(short(String(text??""),how.cut));
  if(wants(p))ask(p.one);
  return `<span data-sn="${n}">${esc(words(p))}</span>`;
}
// A page that was kept as HTML may have been put together before the Chinese was there.
export const renew=root=>paint([...root.querySelectorAll("[data-sn]")]);
// For places that hold plain text only, such as a tooltip: the Chinese or nothing, and the next drawing has it.
export function inChinese(text,about,kind="text"){
  const one=entry(text,about,kind);
  if(one)ask(one);
  return one?.chinese??null;
}
// A chat by the name that the big list shows. The page hears "translated" once its Chinese is there.
export function called(chat){
  const one=chat.parent&&entry(chat.title,chat.id,"text");
  if(one){one.wanted=true;ask(one);}
  return one?.chinese||chat.title;
}
// For a search: the Chinese as far as it is known. Chinese words in the search ask for the rest, because a list never shows all of its
// titles. The page hears of each part that comes ("translated") and searches again.
export function alsoCalled(text,about,query,search=railSearch){
  if(!chineseView)return "";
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
  if(!fresh.later){fresh.fails=0;search.asked.add(key);search.chars+=fresh.text.length;fresh.wanted=true;ask(fresh);}
  return "";
}

// ---- the other language of one item

function label(button,mine){
  const on=mine.some(there);
  button.hidden=!mine.some(p=>!p.base||p.one.chinese!==undefined&&p.one.chinese!==p.text);
  button.textContent=on?tr`Original`:mine.some(p=>wants(p)&&p.one.asked)?tr`Translating…`:tr`Chinese`;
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
  if(!button)return;
  const item=button.dataset.turn,mine=ofItem(item);
  if(!mine.length)return;
  // A second try for what could not be translated before.
  if(!mine.some(there)&&turned.has(item)&&mine.some(p=>!p.base)&&!mine.some(p=>p.one.asked))turned.delete(item);
  if(turned.has(item))turned.delete(item);
  else{
    turned.add(item);
    while(turned.size>MAX_ITEMS)turned.delete(turned.values().next().value);
  }
  for(const p of mine)if(wants(p)){if(!p.one.asked)p.one.fails=p.one.later=0;ask(p.one);}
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
