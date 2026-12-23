// Pieces of work in the chat of a controller. A piece is everything after one answer up to the next answer. Its notes
// stand together in one fold, so none of them looks like the reply to a question the owner asked in the meantime.
import {formats,many,tr} from "./lang.js";
const clock=formats.time;
const SHOWN=3,MOST=4,SOON=8000,LONG=60000;
const make=(tag,name,...inside)=>{const el=document.createElement(tag);el.className=name;el.append(...inside);return el;};
const say=(el,text)=>{if(el.textContent!==text)el.textContent=text;};
const flat=text=>text.replace(/[*`#>]+/g,"").replace(/\s+/g," ").trim().slice(0,240);
// Tells that somebody else is on duty now. It answers nobody, and the work before it is over.
const isDuty=turn=>turn.message.duty===true;
const isNote=turn=>turn.message.final===false,isAnswer=turn=>turn.message.final===true&&!isDuty(turn);

function lasted(ms){
  const seconds=Math.max(1,Math.round(ms/1000)),minutes=Math.round(seconds/60);
  if(seconds<60)return tr`${seconds} s`;
  return minutes<60?tr`${minutes} min`:tr`${Math.floor(minutes/60)} h${minutes%60?" "+tr`${minutes%60} min`:""}`;
}
// The first words of an owner message, as a reminder of which one it was.
function words({text,files=[]}){
  const line=text.split("\n").map(flat).find(Boolean)||files[0]?.name||tr`Message`;
  return (files.some(f=>f.image)?"▧ ":files.length?"▤ ":"")+line.slice(0,80);
}
// Put these elements into the box in this order and move only what stands elsewhere.
function place(box,wanted,at){
  for(const el of wanted)if(el===at)at=at.nextSibling;else box.insertBefore(el,at);
}

export function pieces(log){
  let folds=new Set(),busy=false,running=null;
  // While the running fold is in view, the line over the conversation need not say the same.
  const said=on=>log.closest(".conversation")?.classList.toggle("shows-work",on);
  const watcher=new IntersectionObserver(rows=>said(rows.at(-1).isIntersecting),{root:log,threshold:.6});
  function watch(el){
    if(el===running)return;
    watcher.disconnect();
    said(false);
    running=el;
    if(el)watcher.observe(el);
  }

  function show(el,back){
    log.scrollTop+=el.getBoundingClientRect().top-log.getBoundingClientRect().top-34;
    el.classList.remove("found");
    void el.offsetWidth;
    el.classList.add("found");
    setTimeout(()=>el.classList.remove("found"),1800);
    back?.focus({preventScroll:true});
  }

  function fold(notes,used){
    const known=notes.map(t=>t.fold).find(f=>f&&!used.has(f));
    if(known)return known;
    const name=make("b",""),now=make("span","piece-now"),tag=make("i",""),body=make("div","piece-notes");
    const el=make("details","piece",make("summary","",name,now,tag),body);
    return {el,name,now,tag,body,state:""};
  }
  function paint(piece,notes,answer,used,held,over){
    const f=fold(notes,used),state=answer?"done":busy&&!over?"busy":"left",who=notes[0].message.by==="codex"?"Codex ":"",last=flat(notes.at(-1).message.text);
    used.add(f);
    for(const note of notes)note.fold=f;
    place(f.body,notes.map(t=>t.block),f.body.firstChild);
    say(f.name,who+(state==="busy"?tr`Busy`:tr`Steps`+" · "+tr`${notes.length} ${many(notes.length,"step","steps")}${answer?" · "+lasted(answer.at-piece[0].at):""}`));
    say(f.now,answer?"":last);
    f.now.title=answer?"":last;
    say(f.tag,{busy:tr`Progress, not an answer`,left:tr`No answer yet`,done:""}[state]);
    if(f.state!==state){
      // Someone who reads in the middle of the notes keeps them open.
      if(answer&&f.el!==held)f.el.open=false;
      f.el.dataset.state=f.state=state;
    }
    return f.el;
  }

  // How far a message of the owner got. Only what the server knows, and nothing where the answer stands right below.
  function mark(turn,{during,passed,answer,named}){
    const {step}=turn.message,age=Date.now()-turn.at;
    let text="";
    if(answer)text=named?tr`See the answer ↓`:"";
    else if(step==="stored")text=during||age>SOON?tr`Not delivered yet, saved`:"";
    else if(busy&&passed&&step==="seen")text=(tr`Seen`+" · "+tr`Working`);
    else if(busy)text=during?(step==="seen"?tr`Seen`:tr`Delivered`)+" · "+tr`will answer after the current work`:"";
    else if(age>LONG)text=((step==="seen"?tr`Seen`:tr`Delivered`)+" · "+tr`No answer yet`);
    if(turn.said===text)return;
    turn.said=text;
    turn.mark?.remove();
    turn.mark=null;
    if(!text)return;
    turn.mark=make(answer?"button":"span","said",text);
    if(answer){
      turn.mark.type="button";
      turn.mark.onclick=()=>show(turn.answer.el,turn.answer.quotes?.get(turn));
    }
    turn.el.append(turn.mark);
  }
  // Over an answer: the messages it came after. Without any, it is a report that the controller made by itself.
  function head(turn,asked,early,alone){
    const label=turn.el.firstElementChild,own=label.querySelector(".own");
    if(!alone)own?.remove();else if(!own)label.append(make("span","own","  ·  "+tr`on its own initiative`));
    const key=JSON.stringify([early,...asked.map(q=>[q.n,words(q.message)])]);
    if(turn.key===key)return;
    turn.key=key;
    turn.head?.remove();
    turn.head=turn.quotes=null;
    if(!asked.length&&!early)return;
    const list=turn.head=make("ul","follows");
    turn.quotes=new Map();
    if(asked.length)list.append(make("li","",asked.length>1?tr`In reply to your ${asked.length} messages`:tr`In reply to this`));
    if(early)list.append(make("li","",tr`Written before your last message arrived`));
    const fold=asked.length>MOST;
    for(const [n,q] of asked.entries()){
      const quote=make("button","",make("time","",clock.format(q.at)),make("span","",words(q.message)));
      quote.type="button";
      quote.title=tr`Go to this message`;
      quote.onclick=()=>show(q.el,q.mark);
      turn.quotes.set(q,quote);
      list.append(make("li",fold&&n>=SHOWN?"far":"",quote));
    }
    if(fold){
      const more=make("button","",tr`${asked.length-SHOWN} more`);
      more.type="button";
      more.onclick=()=>{list.classList.remove("many");more.parentNode.remove();};
      list.classList.add("many");
      list.append(make("li","",more));
    }
    label.after(list);
  }

  // Numbers, not arrival, decide the order. So late, repeated and older messages all end in the same picture.
  // `held` is what the reader is in the middle of.
  function arrange(turns,held){
    const all=[...turns.values()].filter(t=>t.n).sort((a,b)=>a.n-b.n);
    if(!all.length)return;
    const line=[],used=new Set(),waiting=[];
    let piece=[],above=null,unsure=false;
    const close=(answer,over=false)=>{
      const notes=piece.filter(isNote),talk=piece.filter(t=>!isNote(t)).map(t=>t.block);
      // The fold stands below the message that began the work, and above everything written while it went on.
      const lead=isNote(piece[0])||isAnswer(piece[0])||piece[0].message.during?0:1;
      if(notes.length)talk.splice(lead,0,paint(piece,notes,answer,used,held,over));
      line.push(...talk);
      piece=[];
    };
    for(const turn of all){
      if(isDuty(turn)&&piece.length)close(null,true);
      piece.push(turn);
      if(isDuty(turn)){close(null);continue;}
      if(isNote(turn))continue;
      if(isAnswer(turn)){
        // A message counts only if the session could know it when it wrote this.
        const asked=waiting.filter(q=>q.turn.message.since<=turn.at),early=!!above&&!isAnswer(above)&&!asked.some(q=>q.turn===above);
        const named=asked.length>1||asked.length===1&&(asked[0].turn!==above||asked[0].during);
        head(turn,named?asked.map(q=>q.turn):[],early,!asked.length&&!!above&&!unsure);
        // Typed into the last moments of a turn, a message may have begun the next one. Then that answer is no report.
        unsure=asked.some(({turn:q})=>q.message.during&&!piece.some(t=>isNote(t)&&t.at>q.message.since));
        for(const q of waiting)q.passed=true;
        for(const q of asked){
          waiting.splice(waiting.indexOf(q),1);
          q.turn.answer=turn;
          mark(q.turn,{answer:turn,named});
        }
        close(turn);
      }else waiting.push({turn,during:turn.message.during||piece.length>1});
      above=turn;
    }
    if(piece.length)close(null);
    for(const {turn,during,passed} of waiting)mark(turn,{during,passed});
    place(log,line,log.querySelector(".welcome").nextSibling);
    for(const old of folds)if(!used.has(old))old.el.remove();
    folds=used;
    watch([...used].find(f=>f.state==="busy")?.el||null);
  }
  return {arrange,
    working(value){busy=value;},
    // Keep the numbers and marks of a message that has them. Those of a Codex conversation do not.
    note(turn,message,el){
      if(message.step===undefined&&message.final===undefined)return;
      Object.assign(turn,{n:Number(message.id),message,at:message.at,el});
      turn.block.className="chat-item";
    },
    clear(){
      for(const f of folds)f.el.remove();
      folds=new Set();
      watch(null);
    }};
}
