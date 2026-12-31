// Keep only the current page's in-memory view. History, live input and
// missed-item recovery all address the same (turn ID, item ID) pair.
import {serverNow} from "./clock.js";
import {english,formats,say,tr} from "./lang.js";
import * as ui from "./ui.js";
import {richText,words} from "./media.js";
import {pieces} from "./pieces.js";
import * as shown from "./shown.js";
const {other,ownFirst,ownRest,whenShown}=shown,{explainTerms}=ui;
const make=(tag,name,text="")=>{const el=document.createElement(tag);el.className=name;el.textContent=text;return el;};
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
const told=({role,by,text,failure})=>english?text:by==="hub"?say(text):
  failure&&text.endsWith(failure)?text.slice(0,-failure.length)+say(failure):
  role==="owner"&&/^\[(DECISION|QUESTION BACK|NEW PROJECT)\]/.test(text)?text.split("\n").map(say).join("\n"):text;
export function timeline(log, older, open, speaker, thumbs, about=""){
  const turns = new Map(), work = pieces(log,about);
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
    for(const {rows} of turns.values())for(const [id,row] of rows)if(row.words?.seal)sealed(row,id);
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
  // Rows are in screen order. Skip the two controls above the history, which can be hidden.
  function firstVisible(box,top){
    const rows=box.children;
    let low=0,high=rows.length;
    while(low<high){
      const mid=(low+high)>>>1,row=rows[mid];
      if(row===older||row===welcome||row.getBoundingClientRect().bottom<=top)low=mid+1;
      else high=mid;
    }
    return rows[low];
  }
  // Whoever reads at the end stays at the end. Everyone else keeps the line they are reading, whatever folds above it.
  function steady(change, end=nearEnd()){
    const top=log.getBoundingClientRect().top, tall=log.scrollHeight;
    const seen=end?null:firstVisible(log,top);
    const held=seen?.getBoundingClientRect().top<top?seen:null;
    // Older notes can join the very fold being read. Its top stays put while the note moves.
    const anchor=held?.open?firstVisible(held.querySelector(".piece-notes"),top)||held:seen;
    const was=anchor?.getBoundingClientRect().top;
    change(held);
    if(end){if(log.scrollHeight!==tall)scroll();}
    else if(anchor?.isConnected)log.scrollTop+=anchor.getBoundingClientRect().top-was;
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
  // The message as this page sent it gives way to the one the server kept.
  function settle(turn){
    if(!turn.pending)return;
    turn.rows.get("draft")?.el.remove();
    turn.rows.delete("draft");
    turn.pending=false;
  }
  function links(row,ids,message){
    row.ids=ids.join(",");
    row.links?.remove();
    if(!ids.length)return;
    const group=row.links=document.createElement("span"),count=document.createElement("button");
    group.className="ov-assignments";
    // How many requests were understood, before anything else: a missing one shows at a glance. A tap opens them with their titles.
    count.type="button";count.className="as-count";count.dataset.go="briefing/tasks/"+about+"/"+message;
    count.textContent=tr`Tasks from this message: ${ids.length}`;
    group.append(count);
    for(const id of ids){
      const button=document.createElement("button");
      button.type="button";
      button.className="soft";
      button.dataset.go=about==="host"&&/^\d+$/.test(id)?"plan/"+id:"task/"+about+"/"+id;
      button.textContent=id;
      group.append(button);
    }
    row.el.append(group);
  }
  // On resume the first status line can arrive before the messages it describes.
  let taskLinks={};
  function tasks(changes){
    taskLinks=changes;
    const updates=[];
    for(const [id,ids] of Object.entries(changes)){
      const row=turns.get("m"+id)?.rows.get(id);
      if(row?.el.classList.contains("owner")&&row.el.dataset.by!=="hub"&&(row.ids||"")!==ids.join(","))updates.push([row,ids,id]);
    }
    if(updates.length)steady(()=>updates.forEach(update=>links(...update)));
  }
  // The owner's own words in another chat. Where they arrived a seal says where and when they were said. Where they were said stands who has
  // them, with a way to take them back. Both can change later, see marks() in hub/seal.py.
  let passedOn={};
  function sealed(row,id){
    const {seal,passed,role}=row.words,signs=[];
    row.passed?.remove();row.passed=null;
    if(role!=="owner"||!seal&&!passed)return;
    const group=row.passed=make("aside","passed-on");
    if(seal){
      const way=make("button","own-seal",tr`Your own words · said in ${seal.title} · ${clock(new Date(seal.at))}`),whole=make("details","as-said"),head=make("summary","",tr`All that the controller got`);
      way.type="button";way.dataset.go="message/"+seal.from+"/"+seal.number;way.title=tr`Open the message itself`;
      whole.append(head,make("p","",seal.whole));
      signs.push(way,...(passed?.back?[make("span","",tr`You took it back. What is done stays`)]:[]),whole);
    }
    for(const to of passed?.to||[]){
      const line=make("span","",(to.state!=="back"?tr`Passed on to ${to.title}`:tr`Taken back from ${to.title}`)+" · "+(to.state==="way"?tr`on its way`:to.state==="there"?tr`Delivered`:to.had?tr`what is done stays`:tr`it never arrived`));
      signs.push(line);
      if(to.state==="back")continue;
      const button=make("button","soft",tr`Take back`);
      button.type="button";button.setAttribute("aria-label",tr`Take back from ${to.title}`);
      button.onclick=async()=>{
        button.disabled=true;
        try{
          await ui.answer(fetch("/controller/back",{method:"POST",mode:"same-origin",redirect:"error",cache:"no-store",headers:{"X-Hub":"1","Content-Type":"application/json"},
            body:JSON.stringify({target:about,message:Number(id),to:to.space})}),tr`Not taken back. Try again.`);
          line.textContent=tr`Taken back from ${to.title}`;button.remove();
        }catch(error){line.textContent=error.message;button.disabled=false;}
      };
      signs.push(button);
    }
    group.append(...signs);
    row.body.after(group);
  }
  function passed(changes){
    passedOn=changes;
    const updates=[];
    for(const [id,mark] of Object.entries(changes)){
      const turn=turns.get("m"+id),row=turn?.rows.get(id);
      if(row?.words&&JSON.stringify(row.words.passed)!==JSON.stringify(mark))updates.push([turn,row,id,mark]);
    }
    if(updates.length)steady(()=>{
      for(const [turn,row,id,mark] of updates){
        row.words.passed=mark;
        if(turn.message)turn.message.passed=mark;
        sealed(row,id);
      }
    });
  }
  function put(turn,message,incremental=false,complete=false){
    const controllerNote=message.controllerNote&&complete?shown.controllerNote(message,about):null;
    // The display copy may be localized. Keep the delivery message untouched.
    message=message.takenBack?{...message,text:say(message.said),said:null}:
      {...message,text:controllerNote?message.text:told(message)};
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
    // The server says which notes stand open like an answer: hub/standing.py. After the turn, one that the answer repeats goes back into the fold.
    // A notice of the Hub never lies in a fold.
    const note=message.final===false&&!message.open&&!message.notice;
    if(row.note!==note){
      // A note may turn out to be the answer once the turn has ended.
      Object.assign(row,{note,at:undefined,source:undefined});
      row.el.className=note?"note":"bubble "+role;
    }
    work.note(turn,message,row.el,controllerNote);
    if(!row.label.textContent || at && row.at!==at){
      row.at=at;
      const usual=role==="owner"?message.by==="hub"?"Hub":tr`You`:typeof speaker==="function"?speaker():speaker,name=role==="owner"||typeof speaker!=="function"?usual:speaker(message.by);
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
      if(role==="owner"&&(message.seal||message.passed||passedOn[id])){
        row.words={role,seal:message.seal,passed:passedOn[id]||message.passed};
        message.passed=row.words.passed;
        sealed(row,id);
      }else if(role==="owner")row.words={role};
      const assigned=message.tasks||taskLinks[id];
      if(role==="owner"&&message.by!=="hub"&&assigned&&(row.ids||"")!==assigned.join(","))links(row,assigned,id);
      // The key of a file changes with the connection. Its place in the conversation does not.
      const files=(message.files||[]).map((f,i)=>({...f,id:id+"/"+i+"/"+(f.gone?"gone":f.revision||"")+"/"+f.name}));
      const keys=files.map(f=>f.key+(f.src||"")+":"+f.id).join(",");
      const noteKey=controllerNote&&JSON.stringify(controllerNote);
      if(!row.complete || row.source!==message.text || row.keys!==keys || row.noteKey!==noteKey){
        row.noteKey=noteKey;
        const write=text=>richText(row.body,text,files,open,role==="agent",thumbs),item="chat/"+about+"/"+id;
        row.other?.remove();
        row.other=null;
        if(role==="agent" && message.by==="hub" && note){
          // Only a verified controller note can supply a destination. Hub receipts stay local.
          const {header,notice,body=message.text,localized,about:destination=""}=controllerNote||{};
          let content=row.body;
          if(header){
            const title=document.createElement("b"),warning=document.createElement("small");
            title.textContent=header;
            warning.textContent=notice;
            content=document.createElement("p");
            row.body.replaceChildren(title,document.createElement("br"),warning,content);
          }
          whenShown(row.body,body,destination,text=>{
            if(header)content.replaceChildren(...text.split("\n").flatMap((line,i)=>i?[document.createElement("br"),line]:[line]));
            else content.textContent=text;
          },{item,localized});
          if(row.body.dataset.sn){
            row.body.insertAdjacentHTML("afterend",other(item));
            row.other=row.el.querySelector(".other");
          }
        }else if(role==="agent" && message.by!=="hub"){
          whenShown(row.body,message.text,about,write,{item,have:message.shown});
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
      settle(turn);
      for(const m of entry.messages){
        // A fresh watch already includes the parts queued by the old one.
        if(!prepend && deltas.get(m.id)?.turn===entry.id)deltas.delete(m.id);
        put(turn,m,false,m.complete!==false);
      }
    }
    if(prepend || !log.dataset.paged){
      older.hidden=!data.cursor;
      older.dataset.cursor=data.cursor||"";
      // Long reads continue in a bounded text window. Keep the rich chat and its cursor intact.
      const first=data.turns[0]?.id;
      older.dataset.around=turns.size>=120&&/^m[1-9]\d{0,17}$/.test(first)?first.slice(1):"";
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
          if(message.role==="owner")settle(turn);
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
  function accepted(id,text,said){
    // The watch can be faster than the answer to the sending.
    if(turns.get(id)?.rows.size)return scroll();
    const turn=group(id);
    turn.pending=true;
    welcome.hidden=true;
    if(said!==undefined)turn.block.className="chat-item";  // A seat: its row looks the same when it comes.
    put(turn,{id:"draft",role:"owner",text,said,at:serverNow()},false,said!==undefined);
    scroll();
  }
  function clear(){
    cancelAnimationFrame(frame);frame=0;deltas.clear();
    for(const {block} of turns.values())block.remove();
    turns.clear();taskLinks={};
    line.remove();
    work.clear();
    delete log.dataset.paged;
    older.hidden=true;
    delete older.dataset.cursor;
    delete older.dataset.around;
    welcome.hidden=false;
  }
  // Once the chat reports its controller choices, label earlier replies with the provider that wrote them.
  function rename(){
    for(const el of log.querySelectorAll("[data-by]")){
      const who=el.querySelector(".who"),name=speaker(el.dataset.by);
      if(!who?.firstChild || who.firstChild.data===name)continue;
      who.firstChild.data=name;
      who.className=name===speaker()?"who usual":"who";
    }
  }
  return {get crowded(){return crowded();},page,tasks,passed,live,working,began,accepted,clear,scroll,nearEnd,rename};
}
