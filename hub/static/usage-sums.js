// The numbers behind the usage page: periods, shares, what changed, and a few sentences that follow from them by fixed rules.
// No page code in here. Times are seconds, days are those of the clock of the browser.
// Channels are never added together. Where a channel records the context that is read again apart (Claude, Grok), its measure
// is the rest: read for the first time, stored and written. Codex and others give one sum with the repeated context inside.
import {deviceFormat,english,large,locale,lower,many,number,roundPercent,tr} from "./lang.js";
export const makers=["claude","codex","grok","gemini","deepseek","openai"];
export const short={codex:"Codex",claude:"Claude",gemini:"Gemini",grok:"Grok",deepseek:"DeepSeek",openai:"OpenAI API"};
export const ranges={"1h":tr`Last hour`,"24h":tr`Last 24 hours`,"7d":tr`Last 7 days`,all:tr`All`};
export const before={"1h":tr`the hour before`,"24h":tr`the 24 hours before`,"7d":tr`the 7 days before`};
export const FORECAST_AGE=600;
const HOUR=3600,DAY=24*HOUR,KEPT=32,LOOSE="No project";
const plus=(a,b)=>a+b;
const space=english?" ":"";  // Between two sentences.
const cut=(n,d)=>String(Number(n.toFixed(d)));
const grouped=n=>number.format(Math.round(n));
export function brief(n){
  if(n<(english?1e3:1e4))return grouped(n);
  return large(n,v=>v>=1000?grouped(v):cut(v,v>=100?0:v>=10?1:2));
}
export const percent=(n,total)=>{if(!total)return "—";const v=100*n/total;return n&&v<1?tr`under 1%`:roundPercent(v)+"%";};
export const span=seconds=>{
  const hours=Math.max(0,Math.round(seconds/HOUR));
  return hours>=48?tr`${Math.floor(hours/24)} ${many(Math.floor(hours/24),"day","days")}${hours%24?" "+tr`${hours%24} h`:""}`:hours?tr`${hours} h`:tr`under 1 h`;
};
const format=deviceFormat("en-US",{hourCycle:"h23",month:"numeric",day:"numeric",hour:"2-digit",minute:"2-digit",second:"2-digit"});
const local=at=>Object.fromEntries(format.formatToParts(at*1000).map(p=>[p.type,p.value]));
const zoned=deviceFormat(locale,{hourCycle:"h23",hour:"2-digit",minute:"2-digit",timeZoneName:"shortOffset"});
export function clock(at,offset=false){
  if(offset)return zoned.format(at*1000);
  const p=local(at);return p.hour+":"+p.minute;
}
const month=deviceFormat(locale,{month:"short",day:"numeric"});
export const day=at=>month.format(at*1000);
export function mark(at){const p=local(at);return p.month+"/"+p.day;}
export function midnight(at,back=0){
  const d=new Date(at*1000);
  return new Date(d.getFullYear(),d.getMonth(),d.getDate()-back).getTime()/1000;
}

// Where the columns of a period begin, and now as the last end. The column that is still running is shorter.
export function edges(key,now,first=now){
  const size={"1h":300,"24h":HOUR}[key],marks=[];
  if(size){
    const offset=new Date(now*1000).getTimezoneOffset()*60;
    for(let i=key==="1h"?11:23;i>=0;i--)marks.push((Math.floor((now-offset)/size)-i)*size+offset);
  }
  else{
    const days=key==="7d"?7:Math.min(KEPT,Math.max(1,Math.round((midnight(now)-midnight(first))/DAY)+1));
    for(let i=days-1;i>=0;i--)marks.push(midnight(now,i));
  }
  return [...marks,now];
}

const empty=()=>({value:0,again:0,calls:0,context:0,was:0});
export const countsOld=(s,now)=>!s?.at||!!s.unavailable||s.at>now+30||!s.manual&&now-s.at>600;
function channel(data,maker,key,marks){
  const source=data.sources[maker],full=key==="all",from=marks[0],now=data.now,earlier=from-(now-from),last=marks.length-2;
  // Read at least twice and since then: only so a project without use is a true 0.
  if(!source?.at||!full&&!(source.samples>=2&&(source.at>from||key==="today"&&source.at===from)))return null;
  const stopped=countsOld(source,now);
  const split=!!source.again,projects=new Map();
  const project=name=>{
    if(!projects.has(name))projects.set(name,{name,title:data.spaces?.[name]?.title||(name===LOOSE?tr`No project`:name),space:data.spaces?.[name]?.id||"",...empty(),columns:Array(last+1).fill(0)});
    return projects.get(name);
  };
  for(const [name,total] of Object.entries(source.totals||{})){
    const p=project(name),again=source.again?.[name]||0;
    if(full)Object.assign(p,{value:total-again,again,calls:source.calls?.[name]||0,context:source.context?.[name]||0});
  }
  for(const [name,list] of Object.entries((key==="1h"?data.minutes:data.hours)?.[maker]||{}))
    for(const [at,amount,again=0,calls=0,context=0] of list){
      if(at>now)continue;
      if(at>=from){
        const p=project(name);
        let i=last;while(at<marks[i])i--;
        p.columns[i]+=amount-again;
        if(!full){p.value+=amount-again;p.again+=again;p.calls+=calls;p.context+=context;}
      }else if(at>=earlier)project(name).was+=amount-again;
    }
  const list=[...projects.values()].sort((a,b)=>b.value-a.value||a.title.localeCompare(b.title,locale));
  const sum=name=>list.map(p=>p[name]).reduce(plus,0);
  return {maker,split,projects:list,value:sum("value"),again:sum("again"),calls:sum("calls"),context:sum("context"),was:sum("was"),
    // The time before is only compared when all of it was recorded.
    compared:!full&&!stopped&&!source.manual&&!source.filling&&!source.missing&&!(source.gap>earlier)&&source.since<=earlier&&sum("was")>0,
    late:!full&&!source.manual&&source.since>from,
    stopped,incomplete:stopped||!!source.filling||!!source.missing||source.gap>from};
}
export const today=(data,maker)=>channel(data,maker,"today",[midnight(data.now),data.now]);
export function period(data,key){
  const starts=Object.values(data.hours||{}).flatMap(v=>Object.values(v)).flatMap(rows=>rows.length?[rows[0][0]]:[]);
  const marks=edges(key,data.now,Math.min(data.now,...starts)),all=makers.map(k=>channel(data,k,key,marks));
  const used=c=>c?.value||c?.again;
  return {key,marks,from:marks[0],now:data.now,channels:all.filter(used),
    idle:all.filter(c=>c&&!used(c)&&!c.incomplete).map(c=>c.maker),unknown:makers.filter((k,i)=>!all[i]||!used(all[i])&&all[i].incomplete)};
}

// How long the rest of an account lasts at the speed seen since the last fixed point. Percentages of the maker, no Token.
export function forecast(limit,now){
  const w=limit?.windows?.find(w=>w.minutes===10080&&!w.family);
  const reset=limit?.pace?.earlyReset??w?.reset;
  if(!w||w.observedAt!=null||limit.unavailable||limit.manual||limit.at>now+30||now-limit.at>FORECAST_AGE||!(reset>now))return null;
  const seen=limit.at-w.baseAt,grown=w.used-w.baseUsed,left=100-w.used;
  const lasts=seen>=2*HOUR&&grown>=3-1e-12?left/grown*seen:null;
  return {left,seen,reset:reset-now,lasts,short:lasts!=null&&lasts<reset-now};
}

// One sentence over everything: where each channel goes.
export function lead(p){
  if(!p.channels.length)return tr`${ranges[p.key]}: no usage recorded yet.`;
  return tr`${p.key==="all"?tr`So far`:ranges[p.key]}: ${p.channels.slice(0,3).map(c=>{
    if(!c.value)return tr`${short[c.maker]} recorded only cache reads`;
    const [top]=c.projects,share=percent(top.value,c.value);
    return top.name===LOOSE?tr`${share} of ${short[c.maker]} belongs to no project`:tr`${short[c.maker]} went mostly to ${top.title} (${share})`;
  }).join(tr`, `)}.`;
}
// What stands in the card of a channel, above its pictures.
export function story(data,p,c){
  const said=[],notes=[],say=(text,tone="")=>said.push({text,tone}),s=data.sources[c.maker],at=t=>day(t)+" "+clock(t);
  const stopped=countsOld(s,data.now);
  let text="";
  if(c.compared&&!stopped){
    const change=(c.value-c.was)/c.was,most=c.projects.reduce((x,y)=>Math.abs(y.value-y.was)>Math.abs(x.value-x.was)?y:x);
    text=Math.abs(change)<.1?tr`About the same as ${before[p.key]}.`:change>=1?tr`${cut(c.value/c.was,1)} times as much as ${before[p.key]}.`:
      change>0?tr`${roundPercent(100*change)}% more than ${before[p.key]}.`:tr`${roundPercent(-100*change)}% less than ${before[p.key]}.`;
    if(Math.abs(most.value-most.was)>=c.was/10)text+=space+(most.value>most.was?tr`The biggest change is ${most.title}, up from ${brief(most.was)} to ${brief(most.value)}.`:tr`The biggest change is ${most.title}, down from ${brief(most.was)} to ${brief(most.value)}.`);
  }
  const tail={"24h":6,"7d":2}[p.key];
  if(tail&&!c.incomplete&&!stopped){
    // Faster now than earlier in the same period. The time before the first record does not count as slow.
    const n=p.marks.length-1,middle=p.marks[n-tail],early=middle-Math.max(p.from,c.late?s.since:0),recent=p.now-middle;
    const faster=early<recent?[]:c.projects.filter(x=>x.name!==LOOSE).map(x=>({x,now:x.columns.slice(-tail).reduce(plus,0)/recent,then:x.columns.slice(0,-tail).reduce(plus,0)/early}))
      .filter(v=>v.now>=1.5*v.then&&v.now*recent>=c.value/50).sort((x,y)=>(y.now-y.then)-(x.now-x.then));
    if(faster.length){
      const {x,now,then}=faster[0],[unit,word,time]=p.key==="24h"?[HOUR,tr`Per hour`,tr`6 hours`]:[DAY,tr`Per day`,tr`two days`];
      text+=(text&&space)+tr`${x.title} is speeding up: about ${brief(now*unit)} ${lower(word)} in the last ${time}, ${then?tr`about ${brief(then*unit)} ${lower(word)}`:tr`no usage`} before.`;
    }
  }
  if(text)say(text);
  // Why the plain sums look so large: with every answer the model reads the whole conversation so far once more.
  if(c.calls&&c.context)say(tr`${brief(c.calls)} ${many(brief(c.calls),"answer","answers")}, each reading ${brief(c.context/c.calls)} tokens of context on average.${c.value&&c.again>=c.value?tr` The AI reread ${brief(c.again)} tokens, ${cut(c.again/c.value,c.again>=10*c.value?0:1)}× the amount of new content.`:""}`);
  const f=forecast(data.limits[c.maker],data.now);
  if(f?.lasts)say(tr`${Number(roundPercent(f.left,1))}% of the account is left. At the speed of the last ${span(f.seen)}, ${f.short?tr`it runs out in about ${span(f.lasts)}, ${span(f.reset-f.lasts)} before the reset.`:tr`it lasts until the reset.`}`,f.short?"warn":"");
  if(!c.split)notes.push(tr`These numbers include context that was read again, so they cannot be compared with Claude.`);
  if(c.late)notes.push(tr`Recording only started ${at(s.since)}, so this period is incomplete and the real usage is higher.`);
  if(s.filling)notes.push(tr`Older records are still being read, so the numbers will grow.`);
  if(s.missing)notes.push(tr`${s.missing} without readable usage`);
  if(stopped)notes.push(tr`Nothing was read lately. The numbers stop at ${at(s.at)}.`);
  if(notes.length)say(notes.join(space),"note");
  return said;
}

// How the records of a channel limit what the page can say. It stands with the sources, not beside the pictures.
export function gaps(source){
  if(!source?.at||source.manual)return "";
  const at=t=>day(t)+" "+clock(t);
  return tr`Records start ${at(source.since)}, so earlier periods cannot be compared.${source.gap?tr` Collecting stopped for a while before ${at(source.gap)}, and usage from that gap is not included.`:""}`;
}

// Clean numbers for the side of the columns: at most four lines.
export function ticks(most){
  if(!(most>0))return [];
  const power=10**Math.floor(Math.log10(most)),step=[.2,.25,.5,1,2,2.5,5].map(n=>n*power).find(s=>most/s<=4);
  return Array.from({length:Math.ceil(most/step-1e-9)},(_,i)=>(i+1)*step);
}
