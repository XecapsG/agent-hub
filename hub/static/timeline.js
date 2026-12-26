// Keep only the current page's in-memory view. History, live input and
// missed-item recovery all address the same (turn ID, item ID) pair.
import {serverNow} from "./clock.js";
import {english,formats,say,tr} from "./lang.js";
import {explainTerms} from "./ui.js";
import {richText,words} from "./media.js";
import {pieces} from "./pieces.js";
import {other,ownFirst,ownRest,whenShown} from "./shown.js";
// The minute is enough. The day appears once it is over, and the second is in the tooltip.
const today=()=>{const d=new Date(serverNow());return d.toDateString()+d.getTimezoneOffset();};
function clock(date){
  const now=new Date(serverNow());
  if(date.getFullYear()!==now.getFullYear())return formats.exact.format(date);
  return (date.toDateString()===now.toDateString()?formats.time:formats.day).format(date);
}
const calendars=new Set();
let dayTimer=0, lastDay=today();
function sweep(){
  clearTimeout(dayTimer);dayTimer=0;
  if(document.hidden)return;
  const now=today();
  if(now!==lastDay){
    lastDay=now;
    for(const refresh of calendars)refresh(now);
  }
  if(!calendars.size)return;
  const next=new Date(serverNow());
  next.setHours(24,0,1,0);
  dayTimer=setTimeout(sweep,Math.min(60000,Math.max(1000,next.getTime()-serverNow())));
}
document.addEventListener?.("visibilitychange",sweep);
if(typeof window!=="undefined")for(const kind of ["focus","online"])window.addEventListener?.(kind,sweep);
// What the Hub itself wrote, and its frame around a decision or a new project, in the language of the page. What people and AIs wrote stays.
const told=({role,by,text})=>english?text:by==="hub"?say(text):
  role==="owner"&&/^\[(DECISION|QUESTION BACK|NEW PROJECT)\]/.test(text)?text.split("\n").map(say).join("\n"):text;
// `about` is the chat. `translated`: a page in Chinese shows its answers in Chinese by itself, otherwise only with the button of one answer.
export function timeline(log, older, open, speaker, thumbs, about="", translated=true){
  const turns = new Map(), work = pieces(log,about,translated);
  // Where another session took the chat over. It has read the brief, not what stands above.
  const line=document.createElement("p"),welcome=log.querySelector(".welcome");
  let since=null, day=today(), busy=false;
  line.className="new-session";
  const sessionLine=()=>since?tr`New session since ${clock(new Date(since))}. It knows the brief, not the messages above.`:"";
  function refreshStamps(now=today()){
    if(day===now || !log.isConnected)return;
    day=now;
    for(const {rows} of turns.values())for(const {stamp,body} of rows.values()){
      if(!stamp)continue;
      const date=new Date(stamp.dateTime),text=clock(date);
      stamp.title=formats.second.format(date);
      if(body.title)body.title=stamp.title;
      if(stamp.textContent!==text)stamp.textContent=text;
    }
    if(since){const text=sessionLine();if(line.textContent!==text)line.textContent=text;}
  }
  calendars.add(refreshStamps);
  if(!dayTimer)sweep();
  function arrange(held){
    const text=sessionLine();
    if(line.textContent!==text)line.textContent=text;
    work.arrange(turns,held,since&&{line,since});
    if(!since)line.remove();
  }
  function began(at){
    if(at===since)return;
    since=at;
    steady(arrange);
  }
  const nearEnd = () => log.scrollHeight-log.scrollTop-log.clientHeight < 80;
  const scroll = () => {refreshStamps();log.scrollTop=log.scrollHeight;};
  // Whoever reads at the end stays at the end. Everyone else keeps the line they are reading, whatever folds above it.
  function steady(change, end=nearEnd()){
    const top=log.getBoundingClientRect().top, tall=log.scrollHeight;
    const seen=end?null:Array.from(log.children).find(el=>el!==older && el.getBoundingClientRect().bottom>top);
    const was=seen?.getBoundingClientRect().top;
    change(was<top?seen:null);
    if(end){if(log.scrollHeight!==tall)scroll();}
    else if(seen?.parentNode===log)log.scrollTop+=seen.getBoundingClientRect().top-was;
  }
  function group(id, before=null){
    if(!turns.has(id)){
      const block=document.createElement("div");
      block.className="chat-turn";
      log.insertBefore(block,before?.parentNode===log?before:null);
      turns.set(id,{block,rows:new Map(),latest:-Infinity});
    }
    return turns.get(id);
  }
  function put(turn,message,incremental=false,complete=false){
    message.text=told(message);
    const {id,role,at}=message;
    let row=turn.rows.get(id);
    if(!row){
      const el=document.createElement("div"),label=document.createElement("small"),body=document.createElement("div");
      el.append(label,body);
      turn.block.append(el);
      row={el,label,body,complete:false};
      turn.rows.set(id,row);
    }
    if(row.complete && !complete)return;
    const note=message.final===false;
    if(row.note!==note){
      // A note may turn out to be the answer once the turn has ended.
      Object.assign(row,{note,at:undefined,source:undefined});
      row.el.className=note?"note":"bubble "+role;
    }
    work.note(turn,message,row.el);
    if(!row.label.textContent || at && row.at!==at){
      row.at=at;
      const usual=role==="owner"?message.by?"Hub":tr`You`:typeof speaker==="function"?speaker():speaker,name=role==="owner"||typeof speaker!=="function"?usual:speaker(message.by);
      // Who usually speaks here stands in the title and shows by the side and the face. Only another writer is named in sight.
      const who=document.createElement("span");
      who.className=name===usual?"who usual":"who";
      who.textContent=note?"":name;
      row.label.replaceChildren(who);
      if(message.by)row.el.dataset.by=message.by;
      if(at){
        const stamp=document.createElement("time");
        const date=new Date(at);
        stamp.dateTime=date.toISOString();
        stamp.textContent=clock(date);
        stamp.title=formats.second.format(date);
        if(!note)who.append("  ·  ");
        row.label.append(stamp);
        row.stamp=stamp;
        // Later notes of one run have no visible label, so the time stays in reach.
        row.body.title=role==="agent"?stamp.title:"";
        // A delayed item may precede a message already delivered live.
        // Most arrive in order. Only an older stamp needs to search the rows above it.
        const following=at<turn.latest&&Array.from(turn.block.children).find(el=>el!==row.el && Number(el.dataset.stamp)>at);
        turn.latest=Math.max(turn.latest,at);
        row.el.dataset.stamp=at;
        if(following)turn.block.insertBefore(row.el,following);
        else if(row.el.nextElementSibling)turn.block.append(row.el);
      }
    }
    if(incremental){
      if(!row.body.firstChild)row.body.append(words(""));
      row.body.firstChild.firstChild.appendData(message.text);
    }else if(complete){
      // The key of a file changes with the connection. Its place in the conversation does not.
      const files=(message.files||[]).map((f,i)=>({...f,id:id+"/"+i+"/"+(f.gone?"gone":f.revision||"")+"/"+f.name}));
      const keys=files.map(f=>f.key+(f.src||"")+":"+f.id).join(",");
      if(!row.complete || row.source!==message.text || row.keys!==keys){
        const write=text=>richText(row.body,text,files,open,role==="agent",thumbs),item=note?"":"chat/"+about+"/"+id;
        row.other?.remove();
        row.other=null;
        if(role==="agent" && message.by!=="hub"){
          whenShown(row.body,message.text,about,write,{item,base:translated});
          row.body.insertAdjacentHTML("afterend",other(item));
          row.other=row.el.querySelector(".other");
        }else write(role==="owner"?ownFirst(message.text,message.said):message.text);
        row.help?.remove();
        row.help=role==="agent" && !note?explainTerms(message.text):null;
        if(row.help)row.el.append(row.help);
        row.said?.remove();
        row.said=null;
        if(message.said){  // Put into English before it was sent. The controller has only the English.
          row.said=document.createElement("details");
          row.said.className="as-said";
          const head=document.createElement("summary"),own=document.createElement("p");
          [head.textContent,own.textContent]=ownRest(message.text,message.said);
          row.said.append(head,own);
          row.el.append(row.said);
        }
        row.source=message.text;
        row.keys=keys;
      }
      row.complete=true;
    }else if(!row.body.textContent.startsWith(message.text))row.body.replaceChildren(words(message.text));
  }
  // A seat page holds at most 400 rows. At the next watch get a fresh cursor
  // before releasing older rows. Leave a reader or a playing film in place.
  const crowded=()=>turns.size>400 && nearEnd() && ![...log.querySelectorAll("audio,video")].some(m=>!m.paused);
  function page(data,prepend=false){
    // After a long sleep there may be a gap. Start again at the new cursor so earlier pages can fill it.
    if(!prepend&&turns.size&&data.turns.length&&(!data.turns.some(t=>turns.has(t.id)) || data.cursor&&crowded()))clear();
    const initial=!turns.size;
    steady(held=>fill(data,prepend,held),initial || !prepend && nearEnd());
    if(initial)scroll();
  }
  function fill(data,prepend,held){
    // Walk backwards so a missing turn can be inserted before its known successor.
    let anchor=prepend?log.querySelector(".chat-turn"):null;
    for(const entry of [...data.turns].reverse()){
      const turn=group(entry.id,anchor);
      anchor=turn.block;
      if(turn.pending){
        turn.rows.get("draft")?.el.remove();
        turn.rows.delete("draft");
        turn.pending=false;
      }
      for(const m of entry.messages){
        // A fresh watch already includes the parts queued by the old one.
        if(!prepend && deltas.get(m.id)?.turn===entry.id)deltas.delete(m.id);
        put(turn,m,false,m.complete!==false);
      }
    }
    if(prepend || !log.dataset.paged){
      older.hidden=!data.cursor;
      older.dataset.cursor=data.cursor||"";
    }
    if(prepend)log.dataset.paged="1";
    welcome.hidden=!!turns.size;
    arrange(held);
  }
  const deltas=new Map();
  let frame=0;
  function flush(){
    frame=0;
    if(!deltas.size)return;
    const pinned=nearEnd();
    for(const [id,chunk] of deltas){
      put(group(chunk.turn),{id,role:"agent",text:chunk.text},true);
    }
    deltas.clear();
    if(pinned)scroll();
  }
  function live(event){
    if(event.delta!=null && !event.message){
      const chunk=deltas.get(event.item)||{turn:event.turn,text:""};
      chunk.text+=event.delta;
      deltas.set(event.item,chunk);
      if(!frame)frame=requestAnimationFrame(flush);
      return;
    }
    const messages=event.messages||(event.message&&[event.message]);
    steady(held=>{
      const turn=group(event.turn);
      welcome.hidden=true;
      if(messages){
        for(const message of messages){
          deltas.delete(message.id);
          put(turn,message,false,message.complete!==false);
        }
      }else{
        deltas.delete(event.item);
        put(turn,{id:event.item,role:"agent",text:event.text??event.delta},event.text==null,event.text!=null);
      }
      arrange(held);
    });
  }
  // Whether the session works right now. Known only while the page is connected.
  function working(value){
    value=!!value;
    if(value===busy)return;
    busy=value;
    work.working(value);
    if(turns.size)steady(arrange);
  }
  function accepted(id,text){
    const turn=group(id);
    turn.pending=true;
    welcome.hidden=true;
    put(turn,{id:"draft",role:"owner",text,at:serverNow()});
    scroll();
  }
  function clear(){
    cancelAnimationFrame(frame);frame=0;deltas.clear();
    for(const {block} of turns.values())block.remove();
    turns.clear();
    line.remove();
    work.clear();
    delete log.dataset.paged;
    older.hidden=true;
    delete older.dataset.cursor;
    welcome.hidden=false;
  }
  // Whether somebody can stand in is known only after the first answer about the chat. What is already drawn gets the longer names then.
  function rename(){
    for(const el of log.querySelectorAll("[data-by]")){
      const who=el.querySelector(".who"),name=speaker(el.dataset.by);
      if(!who?.firstChild || who.firstChild.data===name)continue;
      who.firstChild.data=name;
      who.className=name===speaker()?"who usual":"who";
    }
  }
  return {get crowded(){return crowded();},page,live,working,began,accepted,clear,scroll,nearEnd,rename};
}
