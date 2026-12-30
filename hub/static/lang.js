// English and Chinese. The English text in the code is the key, its Chinese stands in chinese.js. docs/language.md has the terms.
//   tr`${n} ${many(n,"task","tasks")} left`    the text in the language of the page. Its key is "{0} {1:task|tasks} left".
//   say(text)          a sentence of the server in the language of the page. What it does not know stays as it is, so it is
//                      never used for what people or AIs wrote.
// many() is a word that goes with a number, upper() and lower() change the first letter. Chinese needs none of the three.
// In chinese.js "{0~}" is itself a sentence of the server. Anything else in a place, such as a title, stays as it was written.
// boot.js has chosen the language before this runs. A choice loads the page again: the drafts are kept, see ultra.js.
export const language=globalThis.document?.documentElement.lang.startsWith("zh")?"zh":"en";
export const english=language==="en";
export const locale=english?"en-US":"zh-CN";
const [table,answers,own]=english?[{},{},{}]:(await import("./chinese.js")).default;
export const missing=new Set();

class Word{
  constructor(value,one,more){this.key=one+"|"+more;this.text=Number(String(value).replace(/<[^>]*>|,/g,""))===1?one:more;}
  toString(){return this.text;}
}
export const many=(value,one,more)=>new Word(value,one,more);
export const upper=value=>english?String(value).replace(/^\p{Ll}/u,c=>c.toUpperCase()):value;
export const lower=value=>english?String(value).replace(/^\p{Lu}/u,c=>c.toLowerCase()):value;
const fill=(text,values)=>text.replace(/\{(\d)(~?)\}/g,(_,n,server)=>server?say(values[n]):values[n]);
const written=(strings,values)=>String.raw({raw:strings},...values);
export function tr(strings,...values){
  if(english)return written(strings,values);
  const key=strings.reduce((all,part,i)=>all+"{"+(i-1)+(values[i-1] instanceof Word?":"+values[i-1].key:"")+"}"+part);
  if(Object.hasOwn(table,key))return fill(table[key],values);
  missing.add(key);
  return written(strings,values);
}

// Sentences with a place for a name or a number, the most exact ones first.
let patterns;
const PLACE=/\{(\d)(?::([^|{}]*)\|([^{}]*))?\}/g;
const plain=text=>text.replace(/[.*+?^${}()|[\]\\]/g,"\\$&");
function pattern(key){
  const places=[];
  let source="",at=0;
  for(const m of key.matchAll(PLACE)){
    source+=plain(key.slice(at,m.index));
    if(m[2]===undefined){places.push(m[1]);source+="([^]*?)";}else source+=`(?:${plain(m[2])}|${plain(m[3])})`;
    at=m.index+m[0].length;
  }
  return [new RegExp("^"+source+plain(key.slice(at))+"$"),places,answers[key]];
}
// With a fallback this is a failure notice. Never echo a transport diagnostic,
// an untranslated reply or an unbounded file name in that space.
export function say(text,fallback){
  if(typeof fallback==="string"){
    if(typeof text!=="string"||text.length>=140)return fallback;
    const message=say(text);
    if(message.length>=140||/[\r\n_]|\b(?:HTTP|Error|ERR)[: ]+\d{3}/.test(message))return fallback;
    if(english ? /\p{Script=Han}/u.test(message)||!/[.!] [A-Z]/.test(message) :
       /[a-z]/i.test(message)||!message.includes("\u8bf7"))return fallback;
    return message;
  }
  if(english||typeof text!=="string"||!/[a-z]/i.test(text))return text;
  if(Object.hasOwn(answers,text))return answers[text];
  const exactness=key=>key.replace(PLACE,"").length;
  patterns??=Object.keys(answers).filter(k=>/\{\d/.test(k)).sort((a,b)=>exactness(b)-exactness(a)).map(pattern);
  for(const [exact,places,meaning] of patterns){
    const found=exact.exec(text);
    if(!found)continue;
    const values=[];
    places.forEach((n,i)=>{values[n]=found[i+1];});
    return fill(meaning,values);
  }
  missing.add(text);
  return text;
}

// How a line begins that the page puts into a draft, see sayThis in floating.js.
export const phrases=english?{picture:"Picture “",named:/^(Report|Task|Picture) “.*”[^”]*:$/}:{picture:own.picture,named:new RegExp(own.named)};

// The first lines on the board of a new workspace, from controller/workspaces.py. Every other line there is its controller's own.
export const starter=text=>["The workspace is new and has no tasks yet","The controller reads the project, then agrees on the first step with you"].includes(text)?say(text):text;

// A picture without a name of its own gets one from the server. Any other name was given by a person or an AI.
export const called=name=>["Picture","Generated picture"].includes(name)?say(name):name;

// Project files can have names Windows cannot save. Keep the original path for the request.
export function downloadName(name){
  const clean=name.replace(/[\\/:*?"<>|\x00-\x1f]/g,"_");
  return /^(?:con|prn|aux|nul|conin\$|conout\$|(?:com|lpt)[0-9\u00b9\u00b2\u00b3]) *(?:\.|$)/i.test(clean)?"_"+clean:clean;
}

export function seatName(t){if(t.name===t.title+" controller")t.name=tr`${t.title} controller`;}

if(!english){
  const {targets}=await import("./targets.js");
  // Pages of your own that hub/extras.py adds bring their own words.
  if(targets.some(t=>t.page))(await import("./own-chinese.js")).default.forEach((words,i)=>Object.assign([table,answers][i],words));
  // The names of the seats are made on the server: the title and "controller".
  targets.forEach(seatName);
  // The parts of the page that stand in ultra.html.
  const words=document.createTreeWalker(document.body,NodeFilter.SHOW_TEXT);
  while(words.nextNode()){const text=words.currentNode,key=text.data.trim();if(Object.hasOwn(table,key))text.data=text.data.replace(key,table[key]);}
  const seat=key=>key.endsWith(" controller")?tr`${key.slice(0,-11)} controller`:table[key];
  for(const node of document.body.querySelectorAll("*"))for(const name of ["title","aria-label","placeholder"]){
    const key=node.getAttribute(name);
    if(key&&seat(key))node.setAttribute(name,seat(key));
  }
}
globalThis.document?.documentElement.classList.remove("translating");

// ---- dates, the same in every part of the page

// A sleeping phone can wake up in another zone. Intl keeps the zone it was created in.
let zone=new Intl.DateTimeFormat().resolvedOptions().timeZone;
globalThis.document?.addEventListener?.("visibilitychange",()=>{
  if(!document.hidden)zone=new Intl.DateTimeFormat().resolvedOptions().timeZone;
});
export function deviceFormat(language,options){
  let saved,formatter;
  function current(){
    if(!formatter||saved!==zone){
      formatter=new Intl.DateTimeFormat(language,options);
      saved=zone;
    }
    return formatter;
  }
  return {get format(){return current().format;},formatToParts:at=>current().formatToParts(at),resolvedOptions:()=>current().resolvedOptions()};
}
// Does this wall time come twice, because summer time ends?
const twice=at=>{
  const d=new Date(at??Date.now()),offset=d.getTimezoneOffset();
  // Try the offset on either side of the change. Some clocks move by half an hour.
  return [-1,1].some(day=>{
    const other=new Date(+d+day*86400000).getTimezoneOffset();
    return other!==offset&&new Date(+d+(other-offset)*60000).getTimezoneOffset()===other;
  });
};
const lang=(chinese,other)=>{
  const options=english?{hourCycle:"h23",...other}:{hour12:false,...chinese},plain=deviceFormat(locale,options);
  if(!other.hour)return plain;
  const zoned=deviceFormat(locale,{...options,timeZoneName:"shortOffset"});  // Only there, or every line of a chat would name the zone.
  return {format:at=>(twice(at)?zoned:plain).format(at),formatToParts:plain.formatToParts,resolvedOptions:plain.resolvedOptions};
};
const short={hour:"2-digit",minute:"2-digit"},day={month:"short",day:"numeric"};
export const formats={
  time:lang(short,short),
  exact:lang({year:"numeric",month:"numeric",day:"numeric",hour:"numeric",minute:"numeric"},{...day,year:"numeric",...short}),
  clock:lang({hour:"numeric",minute:"numeric",second:"numeric"},{...short,second:"2-digit"}),
  day:lang({month:"numeric",day:"numeric",...short},{...day,...short}),
  second:lang({month:"numeric",day:"numeric",...short,second:"2-digit"},{...day,...short,second:"2-digit"}),
  date:lang({month:"long",day:"numeric",weekday:"short"},{weekday:"short",...day}),
};
export const number=new Intl.NumberFormat(locale);
// Large numbers at a glance: 123K and 120M. Chinese counts in units of ten thousand.
export function large(n,cut){
  const [size,unit]=english?n>=999.5e6?[1e9,"B"]:n>=999.5e3?[1e6,"M"]:[1e3,"K"]:n>=99995000?[1e8,own.units[1]]:[1e4,own.units[0]];
  return cut(n/size)+unit;
}

// Keep a partial reading distinct from full and empty, even on a narrow label.
export function roundPercent(value,digits=0){
  const text=value.toFixed(digits);
  if(value>0&&value<100&&(+text===0||+text===100)){
    const finer=Number(value.toFixed(4));
    return String(finer>0&&finer<100?finer:value);
  }
  return text;
}
