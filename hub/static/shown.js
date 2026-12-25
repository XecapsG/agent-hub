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
const texts=new Map();   // Every text once: {about,kind,text,chinese,asked,fails}.
const places=[],known=new Map();  // Where it stands: {one,text,item,cut,base}. Its number is the data-sn of the element.
const items=new Map(),turned=new Set(),draws=new WeakMap();
let queue=[],timer=0,running=0;

// English that somebody would have to read: two words that are no code, address or path, and not in the middle of Chinese, or one alone such as
// "Delete" (but "maker" is the id of somebody). As in controller/chinese.py, which also knows the names.
const KEEP=/```[^]*?(?:```|$)|`[^`\n]+`|https?:\/\/[^\s<>)\]\u3000-\u9fff\uff00-\uffef]+|(?<![\w/.<])[~.]*\/[\w@./-]+|(?=[\w@./-]*(?:\d|[._@-]\w)|[\w@.-]+\/(?:[\w@.-]+\/|(?![\w@.-])))[\w@.-]+\/[\w@./-]*/g;
function foreign(text){
  const bare=text.replace(KEEP,""),words=(bare.match(/[A-Za-z][a-z'’]+/g)||[]).length;
  const signs=(bare.match(/[\u3400-\u9fff]/g)||[]).length;
  return words>=2&&signs<2*words||words===1&&!signs&&!/^\s*[a-z]+\s*$/.test(bare)&&bare.trim().split(/\s+/).length<=3;
}
const short=(text,cut)=>cut&&text.length>cut?text.slice(0,cut)+"…":text;

function entry(text,about,kind){
  if(!chineseView||!about||!text||asIs(about))return null;
  const words=String(text).trim(),key=[about,kind,words].join("\n");
  if(!texts.has(key))texts.set(key,words.length<=SIZE&&foreign(words)?{about,kind,text:words,fails:0}:null);
  return texts.get(key);
}
// The number of a place, or nothing where the text stays as it is.
function place(text,about,{kind="text",item="",cut=0,base=true}){
  const one=entry(text,about,kind);
  if(!one)return undefined;
  const key=[about,kind,item,cut,text].join("\n");
  if(!known.has(key)){
    known.set(key,places.push({one,text:String(text),item,cut,base})-1);
    if(item)items.set(item,[...items.get(item)||[],places.at(-1)]);
  }
  return known.get(key);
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
  const seen=new Set(placed().filter(el=>{const r=el.getBoundingClientRect();return r.bottom>0&&r.top<innerHeight&&r.right>0&&r.left<innerWidth;}).map(el=>places[el.dataset.sn].one));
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
    if(got?.[n]&&typeof got[n]==="string")one.chinese=got[n];
    else if(++one.fails<TRIES){one.later=true;setTimeout(()=>{one.later=false;ask(one);},LATER);}  // Drawing the page again is no reason to hurry.
  });
  const some=new Set(take);
  paint(placed().filter(el=>some.has(places[el.dataset.sn].one)));
  if(take.some(one=>one.wanted&&one.chinese))document.dispatchEvent(new Event("translated"));
}

// ---- drawing

// Whoever reads keeps the line they are reading, also inside of a long answer that is written anew. At the end of a chat it is the end.
const LINES="p,li,tr,h2,h3,h4,pre,dd,article,button";
function still(box,change){
  if(!box?.scrollTop)return change();
  if(box.matches(".dialogue")&&box.scrollHeight-box.scrollTop-box.clientHeight<80){change();box.scrollTop=box.scrollHeight;return;}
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
function paint(all){
  const boxes=new Map();
  for(const el of all){const box=el.closest(".dialogue,.workspace,#flow");boxes.set(box,[...boxes.get(box)||[],el]);}
  for(const [box,some] of boxes)still(box,()=>{
    for(const el of some){
      const p=places[el.dataset.sn],draw=draws.get(el);
      if(draw)draw(there(p)?p.one.chinese:p.text);else el.textContent=words(p);
      if(there(p))near.unobserve(el);
    }
  });
  const changed=new Set(all.map(el=>places[el.dataset.sn].item));
  for(const button of document.querySelectorAll("[data-turn]"))if(changed.has(button.dataset.turn))label(button);
}
// A long chat asks only for what is near the part in sight. What arrived while the chat was away is drawn when it comes back.
const near=chineseView?new IntersectionObserver(rows=>{
  const come=rows.filter(r=>r.isIntersecting).map(r=>r.target).filter(el=>el.dataset.sn&&wants(places[el.dataset.sn]));
  paint(come.filter(el=>there(places[el.dataset.sn])));
  for(const el of come)ask(places[el.dataset.sn].one);
},{rootMargin:"900px 0px",scrollMargin:"900px 0px"}):null;

// `now` is for what has no place of its own on the screen, such as a line of a menu.
export function whenShown(el,text,about,draw,{now=false,...how}={}){
  const n=place(text,about,how),p=places[n];
  near?.unobserve(el);
  if(!p){delete el.dataset.sn;draws.delete(el);return draw(text);}
  el.dataset.sn=n;
  draws.set(el,draw);
  draw(there(p)?p.one.chinese:p.text);
  if(there(p))return;
  if(now)ask(p.one);else near.observe(el);
}
// how: {item, cut: only so many characters, kind: "gist" for a short summary, which is empty until it is there}
export function toRead(text,about,how={}){
  const n=place(text,about,how),p=places[n];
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
  const one=chat.parent&&entry(chat.title,chat.parent,"text");
  if(one){one.wanted=true;ask(one);}
  return one?.chinese||chat.title;
}
// For a search: the Chinese as far as it is known. Chinese words in the search ask for the rest, because a list never shows all of its
// titles. The page hears of each part that comes ("translated") and searches again.
export function alsoCalled(text,about,query=""){
  const one=entry(text,about,"text");
  if(one&&/[\u3400-\u9fff]/.test(query)&&one.chinese===undefined){one.wanted=true;ask(one);}
  return one?.chinese||"";
}

// ---- the other language of one item

function label(button){
  const mine=items.get(button.dataset.turn)||[],on=mine.some(there);
  button.hidden=!mine.some(p=>!p.base||p.one.chinese!==undefined&&p.one.chinese!==p.text);
  button.textContent=on?tr`Original`:mine.some(p=>wants(p)&&p.one.asked)?tr`Translating…`:tr`Chinese`;
}
export function other(item){
  if(!items.has(item))return "";
  const button=document.createElement("button");
  Object.assign(button,{type:"button",className:"other"});
  button.dataset.turn=item;
  label(button);
  return button.outerHTML;
}
// Capture: #floating stops clicks from reaching a viewer dialog behind it.
if(chineseView)document.addEventListener("click",e=>{
  const button=e.target.closest?.("[data-turn]");
  if(!button)return;
  const item=button.dataset.turn,mine=items.get(item);
  // A second try for what could not be translated before.
  if(!mine.some(there)&&turned.has(item)&&mine.some(p=>!p.base)&&!mine.some(p=>p.one.asked))turned.delete(item);
  turned.has(item)?turned.delete(item):turned.add(item);
  for(const p of mine)if(wants(p)){if(!p.one.asked)p.one.fails=p.one.later=0;ask(p.one);}
  paint(placed().filter(el=>places[el.dataset.sn].item===item));
},true);

// ---- the owner's own words

// What they said stands in the Chinese page, and the English that went out is folded below it. In the English page it is the other way round.
export const ownFirst=(text,said)=>chineseView&&said||text;
export const ownRest=(text,said)=>said?chineseView?[tr`The English that went out`,text]:[tr`My own words`,said]:null;
export function ownFold(text,said){
  const rest=ownRest(text,said);
  return rest?`<details class="as-said"><summary>${rest[0]}</summary><p>${esc(rest[1])}</p></details>`:"";
}
