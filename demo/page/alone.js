// The demo without a server: this script answers what the server would answer, in this browser tab. bin/hub demo --export writes the
// folder it lives in. The answers were taken from the real demo, see demo/record.py: `docs` are what the page can read, and every
// action has the steps that change them. Nothing that is typed leaves the page. tests/test_export.py compares it with the server.
//
// A text that begins with \x01 stands for a value that depends on the time: b after the story began, t after the step that brought it,
// n before now, w a reading that moves. The clock of the page starts at the time of the story, in the time zone of the visitor.
(()=>{
  // Two exports can share an origin and even the same tab. Keep reloads in their own folder.
  // desktop.js also uses the name in a regular expression.
  const folder=location.pathname.replace(/\/index\.html$/,"/");
  const HUB="demo-hub:"+new TextEncoder().encode(folder).join("_")+":";
  document.documentElement.dataset.hub=HUB;
  const PLACE=HUB+"-story",LONGEST=3*3600,BEAT=10,FILES=new Set(%FILES%);
  const Real=Date,native=globalThis.fetch?.bind(globalThis),text=new TextEncoder();
  const language=()=>document.documentElement.lang.startsWith("zh")?"zh":"en";
  // The sentences of this script come with the answers. They stand in demo/web.py.
  const told=name=>story.say[name];

  // ---- what a browser may refuse to a page inside another one

  // Without a store the page keeps its things in the name of the window, which stays when the page loads again.
  for(const name of ["localStorage","sessionStorage"]){
    try{
      const store=globalThis[name],key=HUB+"-probe";
      if(store.getItem(key)===null){store.setItem(key,"1");store.removeItem(key);}
      continue;
    }catch{/* Below. */}
    let kept={};
    try{kept=JSON.parse(globalThis.name)[name]||{};}catch{/* Nothing was kept. */}
    const items=Object.assign(Object.create(null),kept);
    const keep=()=>{let all={};try{all=JSON.parse(globalThis.name)||{};}catch{/* The first time. */}all[name]={...items};globalThis.name=JSON.stringify(all);};
    const own={getItem:key=>key in items?items[key]:null,setItem(key,value){items[key]=String(value);keep();},removeItem(key){delete items[key];keep();},
      clear(){for(const key in items)delete items[key];keep();},key:n=>Object.keys(items)[n]??null};
    const store=new Proxy(items,{get:(_,key)=>key==="length"?Object.keys(items).length:own[key]||items[key],set(_,key,value){own.setItem(key,value);return true;}});
    try{Object.defineProperty(globalThis,name,{value:store,configurable:true});}catch{/* The page can do without. */}
  }
  for(const name of ["pushState","replaceState"]){
    const usual=history[name].bind(history);
    history[name]=(state,title,url)=>{
      try{usual(state,title,url);}
      catch{if(String(url).includes("#"))location.hash=String(url).split("#")[1];}
    };
  }
  // Questions of the browser are not shown there. What they protect is invented.
  globalThis.confirm=()=>true;

  // Forms are not sent there either, and then the page never hears of it. It only wants the event, so it gets that alone.
  const submit=(form,submitter=null)=>{
    if(form.noValidate||form.reportValidity())form.dispatchEvent(new SubmitEvent("submit",{submitter,bubbles:true,cancelable:true}));
  };
  HTMLFormElement.prototype.requestSubmit=function(button){submit(this,button);};
  document.addEventListener("click",event=>{
    const button=event.target.closest?.("button,input");
    if(event.defaultPrevented||button?.type!=="submit"||!button.form||button.disabled)return;
    event.preventDefault();
    submit(button.form,button);
  });
  // A frame without an origin of its own may show its pictures and not read them. The page then takes a dark blue for the ground.
  const pixels=CanvasRenderingContext2D.prototype.getImageData;
  CanvasRenderingContext2D.prototype.getImageData=function(x,y,wide,high,...more){
    if(self.origin!=="null")return pixels.call(this,x,y,wide,high,...more);
    const flat=new ImageData(wide,high);
    for(let at=0;at<flat.data.length;at+=4)flat.data.set([84,84,120,255],at);
    return flat;
  };

  // ---- the documents

  const story={began:0,zero:0,docs:{},waves:[],assets:{},following:{},known:{},lanes:new Map(),plays:[],offers:new Map(),journal:[],watchers:new Set(),now:0,length:0,
    first:null,more:null,missing:[]};
  const wall=()=>(Real.now()-story.began)/1000;
  const COPY=value=>value===undefined?undefined:JSON.parse(JSON.stringify(value));

  function walk(value,change){
    if(typeof value==="string")return value[0]==="\x01"?change(value):value;
    if(Array.isArray(value))return value.map(v=>walk(v,change));
    if(value&&typeof value==="object"){const out={};for(const key in value)out[key]=walk(value[key],change);return out;}
    return value;
  }
  const parts=mark=>{const [,date,kind,number]=/^\x01(iso)?([btnwBTN])(.+)$/.exec(mark);return {date,kind:kind.toLowerCase(),milli:kind<"a",number:Number(number)};};
  // A step happened at `at` seconds of the story. Its times stand still from then on.
  const settle=(value,at)=>walk(value,mark=>{
    const {date,kind,milli,number}=parts(mark);
    return kind==="t"?"\x01"+(date||"")+(milli?"B":"b")+(at+number):mark;
  });
  const shown=(value,now=story.now)=>walk(value,function plain(mark){
    const {date,kind,milli,number}=parts(mark);
    if(kind==="w"){
      const wave=story.waves[number],last=wave.length-1,at=Math.floor(now/10)%(2*last);
      const found=wave[at>last?2*last-at:at];
      return typeof found==="string"&&found[0]==="\x01"?plain(found):found;
    }
    const seconds=story.zero+number+(kind==="n"?now:0);
    return date?new Real(seconds*1000).toISOString():milli?Math.round(seconds*1000):Math.round(seconds*1000)/1000;
  });
  const read=name=>shown(story.docs[name]);

  // ---- differences, as demo/record.py writes them

  function apply(value,change){
    if("=" in change)return change["="];
    if("+" in change)return typeof value==="number"?Math.round((value+change["+"])*1e6)/1e6:value;
    if("<" in change)return [...value||[],...change["<"]];
    if(">" in change)return [...change[">"],...value||[]];
    if("[" in change){
      const key=change["["],gone=new Set(change["-"]||[]);
      let rows=(value||[]).filter(row=>!gone.has(row[key]));
      const patches=new Map(change["{"]||[]);
      rows=rows.map(row=>patches.has(row[key])?apply(row,patches.get(row[key])):row);
      for(const [name,behind,fresh] of change.at||[]){
        const row=rows.find(r=>r[key]===name)||fresh;
        if(!row)continue;
        rows=rows.filter(r=>r!==row);
        const at=behind===null?0:behind===true?rows.length:rows.findIndex(r=>r[key]===behind)+1||rows.length;
        rows.splice(at,0,row);
      }
      return rows;
    }
    if(!value||typeof value!=="object")return value;
    const out={...value,...change["*"]};
    for(const name of change["-"]||[])delete out[name];
    for(const name in change["{"])if(name in out)out[name]=apply(out[name],change["{"][name]);
    return out;
  }

  // ---- what happens, in the time of the story

  const quoted=words=>JSON.stringify(words).slice(1,-1);
  // Numbers from 7100000 on are ids of the recording. Every action gets the next ones of this story.
  function mine(value,{ids,swaps}){
    let raw=JSON.stringify(value);
    for(const [from,to] of swaps)raw=raw.split(from).join(to);
    raw=raw.replace(/(^|[^\d.])(7[1-7]00\d{3})(?!\d)/g,(_,before,id)=>{
      if(!ids.has(id))ids.set(id,story.following[id.slice(0,2)]++);
      return before+ids.get(id);
    });
    return JSON.parse(raw);
  }
  const offer=(place,own,parent)=>{
    for(const [key,recording] of Object.entries(place||{}))story.offers.set(mine(key,own),{recording,own,parent});
  };
  function begin(recording,{ids=new Map(),swaps=[]}={}){
    const own={ids:new Map(ids),swaps},play={recording,own,next:0,begun:story.now};
    story.plays.push(play);
    offer(recording.last,own);
    offer(recording.then,own,play);
    const answer=mine(recording.answer,own);
    step(play);
    return shown(settle(answer,story.now));
  }
  const waits=(play,step)=>(step.take||[]).some(chat=>story.lanes.has(chat)&&story.lanes.get(chat)!==play);
  function step(play){
    const now=story.now,step=mine(play.recording.steps[play.next++],play.own);
    // A send stores the message first. A removed or offline guest cannot take it later.
    for(const target of step.take||[]){
      const link=story.docs["chat/"+target]?.about.link;
      if(link==="offline"||link&&!story.docs.targets.some(t=>t.id===target))return stop(play);
    }
    for(const [name,doc] of Object.entries(step.new||{})){
      const fresh=settle(doc,now);
      // A restored chat has the same inbox, including what the visitor wrote before removing it.
      if(name.startsWith("chat/")&&story.docs[name])fresh.turns=story.docs[name].turns;
      story.docs[name]=fresh;
    }
    for(const [name,change] of Object.entries(step.d||{}))if(name in story.docs)story.docs[name]=apply(story.docs[name],settle(change,now));
    Object.assign(story.assets,step.files);
    for(const chat of step.take||[])if(!story.lanes.has(chat))story.lanes.set(chat,play);
    for(const chat of step.free||[])if(story.lanes.get(chat)===play){
      story.lanes.delete(chat);
      // Whoever waited for this chat goes on now.
      for(const other of story.plays){
        const next=other.recording.steps[other.next];
        if(next?.take?.some(c=>mine(c,other.own)===chat))other.begun=Math.max(other.begun,now-next.t+.3);
      }
    }
    if(play.next>1)for(const [key,found] of story.offers)if(found.parent===play)story.offers.delete(key);
    if(play.next>=play.recording.steps.length)stop(play);
    tell();
  }
  function stop(play){
    story.plays=story.plays.filter(p=>p!==play);
    for(const [chat,owner] of story.lanes)if(owner===play)story.lanes.delete(chat);
    for(const [key,found] of story.offers)if(found.parent===play)story.offers.delete(key);
  }
  function advance(to){
    for(;;){
      let first=null,when=to;
      for(const play of story.plays){
        const step=play.recording.steps[play.next],at=Math.max(play.begun+step.t,story.now);
        if(at<=when&&!waits(play,{take:step.take?.map(chat=>mine(chat,play.own))})&&(!first||at<when)){first=play;when=at;}
      }
      if(!first)break;
      story.now=when;
      step(first);
    }
    story.now=Math.max(story.now,to);
  }

  // ---- the chats

  function chat(name){
    const {about,turns,...more}=read("chat/"+name);
    if(about.link==="offline")return {about:{...about,state:"idle",activeTurn:null,turnStartedAt:null},turns,more};
    const last=[...turns].reverse().map(turn=>[turn,turn.messages.at(-1)]).find(([,m])=>m.role==="owner"||m.final);
    // Several messages can wait in one chat, so this is counted and not taken from the recording.
    if(last&&last[1].role==="owner")Object.assign(about,{state:"active",activeTurn:last[0].id,turnStartedAt:last[1].at/1000});
    else if(story.lanes.has(name)&&about.state!=="active")Object.assign(about,{state:"active",activeTurn:last?.[0].id||null});
    return {about,turns,more};
  }
  const line=value=>text.encode(JSON.stringify(value)+"\n");
  function tell(){
    for(const watcher of story.watchers){
      if(!story.docs["chat/"+watcher.chat])continue;
      const {about,turns}=chat(watcher.chat),state=JSON.stringify([about.state,about.activeTurn,about.model,about.effort,about.duty]);
      let changed=state!==watcher.state||story.now-watcher.at>=BEAT;
      for(const turn of turns)for(const message of turn.messages){
        const now=JSON.stringify(message);
        if(watcher.sent.get(message.id)===now)continue;
        watcher.sent.set(message.id,now);
        watcher.out.enqueue(line({turn:turn.id,message}));
        changed=true;
      }
      if(!changed)continue;
      watcher.state=state;watcher.at=story.now;
      const passed=Object.fromEntries(turns.flatMap(t=>t.messages.filter(m=>m.passed).map(m=>[m.id,m.passed])));
      watcher.out.enqueue(line({...about,passed,syncedAt:Date.now()}));
    }
  }
  function watch(name,signal){
    const watcher={chat:name,sent:new Map(),at:story.now,state:"",out:null};
    const body=new ReadableStream({
      start(out){
        watcher.out=out;
        const {about,turns,more}=chat(name);
        for(const turn of turns)for(const message of turn.messages)watcher.sent.set(message.id,JSON.stringify(message));
        watcher.state=JSON.stringify([about.state,about.activeTurn,about.model,about.effort,about.duty]);
        out.enqueue(line({...more,turns,cursor:null,syncedAt:Date.now(),...about,waitingForOwner:false}));
        story.watchers.add(watcher);
      },
      cancel(){story.watchers.delete(watcher);}
    });
    signal?.addEventListener("abort",()=>{
      if(story.watchers.delete(watcher))try{watcher.out.error(new DOMException("aborted","AbortError"));}catch{/* Already closed. */}
    });
    return new Response(body,{headers:{"Content-Type":"application/x-ndjson"}});
  }

  // ---- what the visitor does

  class Refused extends Error{constructor(status,message){super(message);this.status=status;}}
  const refuse=(status,name)=>{throw new Refused(status,told(name));};
  const cannot=()=>refuse(409,"cannot");
  const short=words=>{const first=words.split("\n").find(l=>l.trim()&&!l.startsWith(">"))||words;if(first.length<=60)return first.trim();
    const head=first.slice(0,60);return (/ /.test(head.slice(30))?head.slice(0,head.lastIndexOf(" ")):head.slice(0,-1)).trim()+"…";};
  const [A,B,C]=["ZqAqZ","ZqBqZ","ZqCqZ"];

  function send(name,said){
    const known=story.known[name]||[],number=known.findIndex(words=>new RegExp(words,"i").test(said)),key=`send/${name}/${number<0?"-":number}`;
    // Some answers tell how things stand, and that is different before the story has run its course.
    const recording=story.now<story.length&&story.more.sooner[key]||story.more.actions[key]||story.offers.get(`send/${name}/-`)?.recording;
    if(!recording)cannot();
    const word=number<0?"":known[number].split("|")[0];
    const swaps=[[quoted(A+(word?"\n\n"+word:"")),"ZqZ"],[A,quoted(short(said))],["ZqZ",quoted(said)]];
    return begin(recording,{ids:story.offers.get(`send/${name}/-`)?.own.ids,swaps:[...story.offers.get(`send/${name}/-`)?.own.swaps||[],...swaps]});
  }
  function offered(key,swaps=[]){
    const found=story.offers.get(key),recording=found?.recording||story.more.actions[key];
    if(!recording)return null;
    if(found?.parent)stop(found.parent);
    return begin(recording,found?{ids:found.own.ids,swaps:[...swaps,...found.own.swaps]}:{swaps});
  }
  const said=words=>[[A,quoted(words)]];

  function decide(body){
    if(body.undo)return offered("undo/"+body.undo)||refuse(409,"sent");
    if(body.answers){
      const open=new Set(story.docs.asks.asked.map(item=>item.id));
      const saved=[],refused=[];
      let answer={};
      for(const one of body.answers){
        const words=(one.words||"").trim();
        const done=open.has(one.id)&&offered(`decide/${one.id}/${one.choice||0}/${words?"w":""}`,said(words));
        if(done){answer=done;saved.push(one.id);}else refused.push({id:one.id,reason:told("settled")});
      }
      return {...answer,saved,refused};
    }
    if("resolved" in body)return offered(`resolved/${body.entry}/${body.resolved}`)||cannot();
    if("later" in body)return offered(`later/${body.entry}/${body.later}`)||cannot();
    if("question" in body){
      if(!body.question?.trim())refuse(400,"question");
      return offered("ask/"+body.entry,said(body.question.trim()))||cannot();
    }
    return cannot();
  }

  function project(body){
    if(body.op==="form"||body.op==="progress")return read("project/"+body.op);
    if(body.op!=="submit")return cannot();
    const folder=(body.folder||"").trim().toLowerCase(),title=(body.title||"").trim();
    if(!title||!/^[a-z][a-z0-9-]{1,23}$/.test(folder))refuse(400,"folder");
    if(story.targets.some(t=>t.id===folder)||story.docs["project/progress"].items.some(p=>p.id===folder))refuse(409,"taken");
    const done=begin(story.more.actions.project,{swaps:[[A,quoted(title)],[B,quoted(folder)],[B.toLowerCase(),quoted(folder)],[C,quoted((body.purpose||"").trim().split("\n").join("\n> "))]]});
    return done;
  }

  function seen(number){
    const report=()=>story.docs.reports.items.find(i=>i.id===number);
    const known=report();
    if(known?.fresh)offered("seen/"+number);
    // Whatever the recording did, this one is read now.
    for(const [name,doc] of Object.entries(story.docs))if(/^reports(\/|$)/.test(name)&&doc.items)
      story.docs[name]={...doc,items:doc.items.map(i=>i.id===number&&i.fresh?{...i,fresh:false}:i)};
    return {unread:story.docs.reports.items.filter(i=>i.fresh).length};
  }

  // ---- the settings. Small tables, changed here the way the server changes them.

  const stamp=()=>"\x01b"+story.now;
  const edit=(name,change)=>{story.docs[name]=change(COPY(story.docs[name]))||story.docs[name];};
  function merge(into,change){
    for(const [name,value] of Object.entries(change)){
      if(!value||typeof value!=="object"){into[name]=value;continue;}
      into[name]={...into[name]};
      for(const [key,item] of Object.entries(value))if(item===null)delete into[name][key];else into[name][key]=item;
    }
    return into;
  }
  const digest=value=>{let a=5381,b=52711;for(const c of JSON.stringify(value)){a=a*33^c.codePointAt(0);b=b*31^c.codePointAt(0);}
    return [a,b,a^b,a+b,a-b,b-a,~a,~b].map(n=>(n>>>0).toString(16).padStart(8,"0")).join("");};

  // The same small part of Markdown as hub/markdown.py.
  const safe=value=>value.replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#x27;"}[c]));
  const inline=row=>{
    let out="",at=0;
    for(const m of row.matchAll(/`([^`]+)`|\*\*([^*]+)\*\*|\[([^\[\]]+)\]\(([^()\s]+)\)/g)){
      out+=safe(row.slice(at,m.index))+(m[1]?`<code>${safe(m[1])}</code>`:m[2]?`<strong>${safe(m[2])}</strong>`:/^https?:\/\/\w/.test(m[4])?`<a href="${safe(m[4])}" rel="noreferrer">${safe(m[3])}</a>`:safe(m[0]));
      at=m.index+m[0].length;
    }
    return out+safe(row.slice(at));
  };
  function markdown(body){
    const out=[];
    let list=false;
    for(const row of body.split(/\r?\n/)){
      const check=/^\s*[-*] \[([ xX])\]\s*(.*)$/.exec(row),bullet=/^\s*[-*] (.*)/.exec(row);
      if(!!bullet!==list){out.push(bullet?"<ul>":"</ul>");list=!!bullet;}
      const heading=/^(#{1,6}) (.*)/.exec(row);
      if(bullet)out.push(`<li>${check?(check[1]===" "?"☐ ":"☑ ")+inline(check[2]):inline(bullet[1])}</li>`);
      else if(heading)out.push(`<h${heading[1].length}>${inline(heading[2])}</h${heading[1].length}>`);
      else if(row.trim())out.push(`<p>${inline(row)}</p>`);
    }
    if(list)out.push("</ul>");
    return out.join("");
  }
  const checklist=body=>{const all=body.split(/\r?\n/).map(r=>/^\s*[-*] \[([ xX])\]/.exec(r)).filter(Boolean);return [all.filter(m=>m[1]!==" ").length,all.length];};

  const nextId=rows=>Math.max(0,...rows.map(row=>row.id))+1;
  function plan(method,number,body){
    const rows=story.docs["ultra/host/dashboard"].plans,before=number?story.docs["plans/"+number]:null;
    if(number&&!before)refuse(404,"missing");
    if(before&&body.version!==before.version)refuse(409,"newer");
    const id=number||nextId(Object.keys(story.docs).filter(n=>/^plans\/\d/.test(n)).map(n=>({id:Number(n.slice(6))})));
    const {history=[],html,...old}=before||{...story.defaults.plan,version:0,archived:0};
    const now={...old,...body.fields,id,version:old.version+1,archived:method==="DELETE"?1:"archived" in body?Number(body.archived):old.archived,updated:stamp()};
    if(!now.title.trim())refuse(400,"empty");
    now.checklist=checklist(now.body);
    const plain=({checklist,...rest})=>rest;
    story.docs["plans/"+id]={...now,html:markdown(now.body),history:[{plan_id:id,actor:"demo",at:stamp(),version:now.version,before:before?plain(old):null,after:plain(now)},...history]};
    const {body:_,...row}=now;
    edit("ultra/host/dashboard",d=>{d.plans=[...now.archived?[]:[rows[0]&&"body" in rows[0]?now:row],...d.plans.filter(p=>p.id!==id)];return d;});
    return shown(plain(now));
  }
  function rule(number,body){
    const {version,profile,...fields}=body,known=story.docs["rules/"+number]?.history||[],old=known[0];
    if(number&&version!==old?.version)refuse(409,"newer");
    if(Object.values(fields).some(v=>typeof v!=="string"||!v.trim()))refuse(400,"empty");
    const id=number||nextId(story.docs.rules.items);
    const now={id,version:(old?.version||0)+1,...fields,updated:stamp(),profile:profile===undefined?old?.profile??null:profile};
    story.docs["rules/"+id]={history:[now,...known]};
    edit("rules",d=>{d.items=old?d.items.map(r=>r.id===id?now:r):[...d.items,now];return d;});
    return {id,version:now.version};
  }
  function request(number,body){
    let id=number;
    edit("ultra/host/dashboard",d=>{
      if(number)d.requests=d.requests.map(r=>r.id===number?{...r,status:body.status,updated:stamp()}:r);
      else{
        if(Object.values(body).some(v=>!String(v).trim()))refuse(400,"empty");
        id=nextId(d.requests);
        d.requests=[{...body,id,actor:"demo",status:story.defaults.requests[0],updated:stamp()},...d.requests];
      }
      return d;
    });
    return number?{}:{id};
  }
  function usage(body){
    if(body.account!=="grok-xai")return cannot();
    if(!(body.used>=0&&body.used<=100))refuse(400,"percent");
    const away=body.reset-story.zero-story.now;
    if(!(away>0&&away<=8*86400))refuse(400,"reset");
    edit("usage",d=>{const {label}=d.limits["grok-xai"].windows[0];d.limits["grok-xai"]={at:stamp(),manual:true,unavailable:true,windows:[{label,used:body.used,reset:body.reset,baseAt:stamp(),baseUsed:body.used}]};return d;});
    return {saved:true};
  }
  function context(body){
    edit("contexts",d=>{d.items=d.items.map(i=>i.space===body.space&&i.role===body.role&&i.provider===body.provider?{...i,size:body.size??i.default,changed:body.size==null?null:stamp()}:i);return d;});
    return read("contexts");
  }
  function engine({space,model,effort}){
    edit("chat/"+space,d=>{Object.assign(d.about,{model,effort,waiting:true});return d;});
    tell();
    return {model,effort,waiting:true};
  }
  function device(body){
    if(!["name","remove"].includes(body.op)||body.id===1)refuse(409,"sign");
    edit("devices",d=>{d.devices=body.op==="remove"?d.devices.filter(x=>x.id!==body.id):d.devices.map(x=>x.id===body.id?{...x,name:body.name.trim()||x.name}:x);return d;});
    return read("devices");
  }
  // Pinned and filed cards of a workspace, as profile() in hub/ultra.py keeps them.
  function layout(space,{version,op,value}){
    edit("ultra/"+space+"/index",d=>{
      const prefs=d.prefs;
      if(version!==prefs.version)refuse(409,"newer");
      const cards=Object.fromEntries(d.rows.map(r=>[r.id,r]));
      const done=()=>d.rows.filter(r=>r.state==="done"&&!r.decision&&!r.conflict&&!prefs.pins.includes(r.id)&&!r.awaitingReview&&!r.held);
      if(op==="frequency")Object.assign(prefs,{frequency:value,last:stamp(),kept:{}});
      else if(op==="pin"||op==="tool"){
        const list=prefs[op==="pin"?"pins":"tools"],at=list.indexOf(value);
        if(at>=0)list.splice(at,1);
        else{list.unshift(value);if(op==="pin")delete prefs.hidden[value];}
      }else if(op==="restore"||op==="undo"){
        for(const id of op==="undo"?Object.keys(prefs.undo):[value]){prefs.kept={...prefs.kept,[id]:prefs.hidden[id]};delete prefs.hidden[id];delete prefs.undo[id];}
      }else if(op==="organize"){
        const chosen=value.length?value.map(id=>cards[id]).filter(Boolean):done(),moved={};
        for(const card of chosen)if(!(card.id in prefs.hidden))moved[card.id]=card.revision;
        if(Object.keys(moved).length){prefs.undo=moved;Object.assign(prefs.hidden,moved);}
        prefs.last=stamp();
      }else cannot();
      prefs.version++;
      return d;
    });
    return read("ultra/"+space+"/index");
  }
  // A request on a task page goes to the controller of its project, like a message there.
  function task(body){
    if(body.action==="lookup")return {delivery:"unknown"};
    if(["thumb","preview","model"].includes(body.action))refuse(404,"picture");
    const who=body.recipient||body.reviewer||body.executor;
    send(body.target,[body.id,who&&"@"+who,body.message||body.goal||body.title].filter(Boolean).join(" · "));
    return {id:body.id,action:body.action,space:body.target,delivery:"sent",request:body.request};
  }

  // Everything that changes something. What is done here is kept for a reload of this tab.
  function act(method,path,body){
    let m;
    if(path==="/controller/back"){
      const row=story.docs["chat/"+body.target]?.turns.find(t=>t.id==="m"+body.message)?.messages[0];
      if(!row?.passed?.to?.some(t=>t.space===body.to&&t.state!=="back"))refuse(409,"newer");
      return offered(`back/${body.target}/${body.message}/${body.to}`)||cannot();
    }
    if(path==="/controller/chats"){
      const {target,op}=body,listed=story.docs.targets.some(t=>t.id===target&&t.ai);
      if(!["remove","back"].includes(op)||listed!==(op==="remove"))refuse(409,"newer");
      const result=offered(`chats/${target}/${op}`)||cannot();
      // On a second removal the restored session may still be offline.
      if(op==="remove"){
        const space=story.docs.overview.spaces.find(s=>s.space===result.parent);
        const runs=["idle","busy"].includes(chat(target).about.link);
        for(const row of [...result.removed,...space.removed])if(row.id===target)row.runs=runs;
      }
      return result;
    }
    if(path==="/controller/send")return send(body.target,body.text||"");
    if(path==="/controller/decide")return decide(body);
    if(path==="/controller/project")return project(body);
    if(path==="/controller/shift"&&body.op!=="form")return offered(`shift/${body.target}/${body.op}`)||refuse(409,"shift");
    if(path==="/controller/task")return task(body);
    if(path==="/login/devices")return device(body);
    if(path==="/api/look"){const choice=merge(COPY(story.docs.look.choice),body);story.docs.look={choice};return {choice};}
    if(path==="/api/engine")return engine(body);
    if(path==="/api/effort"){
      const name="collaboration/"+body.space+"/"+body.task;
      if(!story.docs[name]?.given)return cannot();
      edit(name,d=>{Object.assign(d.given,{effort:body.effort,effortTold:false});return d;});
      return {id:body.task,effort:body.effort,told:false};
    }
    if(path==="/api/contexts")return context(body);
    if(path==="/api/project-rules"){
      const {space,action,body:text,id,version}=body;
      const rows=story.docs.rules.projectRules?.[space];
      if(!Array.isArray(rows))return cannot();
      const row=rows.find(r=>r.id===id);
      if(action!=="add"&&(!row||row.version!==version))refuse(409,"newer");
      if(action!=="delete"&&!text?.trim())refuse(400,"empty");
      const number=action==="add"?nextId(rows):id;
      edit("rules",d=>{
        const list=d.projectRules[space];
        if(action==="add")list.push({id:number,version:1,body:text.trim()});
        else if(action==="delete")d.projectRules[space]=list.filter(r=>r.id!==number);
        else Object.assign(list.find(r=>r.id===number),{version:version+1,body:text.trim()});
        return d;
      });
      return {id:number};
    }
    if(path==="/api/usage")return usage(body);
    if(path==="/api/briefing/seen")return {};
    if(path==="/api/going"){
      if("on" in body)edit("overview",d=>{d.spaces.find(s=>s.space===body.space).going={on:body.on};return d;});
      return {};
    }
    if(m=/^\/api\/reports\/(\d+)$/.exec(path))return seen(Number(m[1]));
    if(m=/^\/api\/pictures\/([a-z0-9-]+\/[a-z0-9-]+)$/.exec(path)){
      const key=`pictures/${m[1]}/`+("away" in body?body.away?"away":"back":"seen");
      const done=story.docs["pictures/"+m[1]]&&offered(key);
      // A mark is set once.
      story.offers.delete(key);
      if("seen" in body)delete story.more.actions[key];
      return done||{};
    }
    if(m=/^\/api\/plans(?:\/(\d+))?$/.exec(path))return plan(method,Number(m[1]||0),body);
    if(m=/^\/api\/rules(?:\/(\d+))?$/.exec(path))return rule(Number(m[1]||0),body);
    if(m=/^\/api\/requests(?:\/(\d+))?$/.exec(path))return request(Number(m[1]||0),body);
    if(m=/^\/api\/ultra\/([a-z0-9-]+)\/index$/.exec(path))return layout(m[1],body);
    return cannot();
  }
  function keep(){try{sessionStorage.setItem(PLACE,JSON.stringify({began:story.began,journal:story.journal}));}catch{/* A reload begins the story again. */}}

  // ---- the answers

  const reply=(value,status=200)=>new Response(JSON.stringify(value),{status,headers:{"Content-Type":"application/json"}});
  const lost=what=>{story.missing.push(what);return reply({error:told("part")},404);};
  async function picture(name,small){
    const found=story.assets[name];
    if(!found)return lost("picture "+name);
    const place=found[small?"small":"full"];
    if(place.startsWith("data:"))return new Response(Uint8Array.from(atob(place.split(",")[1]),c=>c.charCodeAt(0)),{headers:{"Content-Type":place.slice(5).split(";")[0]}});
    const got=await native(place),kind={png:"image/png",jpg:"image/jpeg",gif:"image/gif",webp:"image/webp"}[place.split(".").pop()];
    return new Response(await got.arrayBuffer(),{status:got.status,headers:{"Content-Type":kind}});
  }
  async function answer(path,method,raw,signal){
    await ready;
    advance(wall());
    if(method==="GET"){
      if(path==="/login/devices")return reply(read("devices"));
      let m,name=path.replace(/^\/api\//,"");
      if(m=/^(overview\/[a-z0-9-]+)(?:\/([0-9a-f]{64}))?$/.exec(name)){
        if(!story.docs[m[1]])return lost(method+" "+path);
        const {at,stamp:_,...rest}=read(m[1]),mark=digest(rest);
        return reply(mark===m[2]?{space:rest.space,at,stamp:mark,same:true}:{...rest,at,stamp:mark});
      }
      return path!==name&&name in story.docs?reply(read(name)):lost(method+" "+path);
    }
    const body=JSON.parse(raw||"{}");
    // As on the server: who names no chat means the one of the host.
    if(path.startsWith("/controller/"))body.target??="host";
    const name=body.target;
    if(path.startsWith("/controller/")&&name&&["status","history","watch","send","asset"].includes(path.slice(12))&&
        (!story.docs["chat/"+name]||!story.docs.targets.some(t=>t.id===name)))
      return reply({error:told("starting")},503);
    switch(path){
      case "/controller/status":{const about=chat(name).about;return reply({...about,renewed:!!body.renew&&!Object.keys(about.models||{}).length,ticket:"alone",binding:"alone-"+name,boot:"alone",canSteer:true,media:true,lazy:true});}
      case "/controller/history":{const {turns,more}=chat(name);return new Response(line({...more,turns,cursor:null,syncedAt:Date.now()}),{headers:{"Content-Type":"application/x-ndjson"}});}
      case "/controller/watch":return watch(name,signal);
      case "/controller/asset":return picture(body.key,body.small);
      case "/controller/accounts":return reply(read("accounts"));
      case "/controller/consult":return body.op==="index"?reply({items:[]}):body.op==="models"?reply({models:[],timeout:1800}):cannot();
      case "/controller/plugins":return cannot();
      case "/controller/voice":return "report" in body?reply({}):refuse(409,"speech");
      case "/controller/shift":if(body.op==="form")return reply({...read("shift/"+name)});
    }
    if(body.images?.length||body.files?.length)refuse(409,"files");
    await more();
    if(path==="/controller/chats"&&body.op==="look"){
      if(!story.docs.targets.some(t=>t.id===name&&t.ai))refuse(404,"missing");
      const answer=story.more.actions[`chats/${name}/look`]?.answer||cannot(),{about,turns}=chat(name);
      let waiting=0;
      for(const turn of turns)for(const message of turn.messages){
        if(message.role==="agent"&&message.final)waiting=0;
        if(message.role==="owner"&&!message.stopped)waiting++;
      }
      return reply({...answer,link:about.link,waiting});
    }
    const done=act(method,path,body);
    if(path!=="/controller/task"||body.action!=="lookup"){
      const {ticket,request,...plain}=body;
      story.journal.push([Math.round(story.now*10)/10,method,path,plain]);
      keep();
    }
    return path==="/controller/send"?new Response(line(done),{headers:{"Content-Type":"application/x-ndjson"}}):reply(done);
  }
  globalThis.fetch=async(input,options={})=>{
    const path=String(input?.url||input);
    if(!path.startsWith("/")){
      const file=path.split("?")[0];
      return file.startsWith("img/")&&!FILES.has(file)?lost("file "+file):native(input,options);
    }
    if(options.signal?.aborted)throw new DOMException("aborted","AbortError");
    try{return await answer(path.split("?")[0],options.method||"GET",options.body,options.signal);}
    catch(error){
      if(error instanceof Refused)return reply({error:error.message},error.status);
      console.error(error);
      story.missing.push(`${options.method||"GET"} ${path}: ${error.message}`);
      return reply({error:told("wrong")},500);
    }
  };
  // Files are sent this way, because fetch reports no progress.
  globalThis.XMLHttpRequest=class{
    constructor(){this.upload={};this.status=0;this.responseText="";}
    open(){}
    setRequestHeader(){}
    abort(){this.onabort?.();}
    send(){setTimeout(()=>{this.status=400;this.responseText=JSON.stringify({error:told("files")});this.onload?.();},50);}
  };
  // Pictures that the server gives out by the number of a report, a question or a review.
  const shape=/^(\/(?:pictures|reports|asks)\/.+?)(\/small)?$/,plain=Object.getOwnPropertyDescriptor(HTMLImageElement.prototype,"src");
  function place(address){
    const [,name,small]=shape.exec(address.split("?")[0]),found=story.assets[name];
    if(!found)story.missing.push("picture "+address);
    return found?found[small?"small":"full"]:"";
  }
  // The page reads the address again to find the larger one, so it gets the one it gave.
  Object.defineProperty(HTMLImageElement.prototype,"src",{...plain,
    get(){return this.dataset.from||plain.get.call(this);},
    set(value){
      const ours=shape.test(value);
      if(ours)this.dataset.from=value;else delete this.dataset.from;
      plain.set.call(this,ours?place(value):value);
    }});
  const inside=Object.getOwnPropertyDescriptor(Element.prototype,"innerHTML");
  Object.defineProperty(Element.prototype,"innerHTML",{...inside,set(value){
    inside.set.call(this,String(value??"").replace(/ src="(\/(?:pictures|reports|asks)\/[^"]+)"/g,(_,address)=>` src="${place(address)}" data-from="${address}"`));
  }});

  // ---- the beginning. start.js calls this when the language is known.

  let ready=new Promise(()=>{}),rest;
  const more=()=>rest||=(async()=>{story.more=await (await native(`story/${language()}-more.json`)).json();})();
  const clock=()=>{
    const now=()=>story.zero*1000+Real.now()-story.began;
    globalThis.Date=class extends Real{
      constructor(...given){given.length?super(...given):super(now());}
      static now(){return now();}
    };
  };
  async function open(){
    let kept=null;
    try{kept=JSON.parse(sessionStorage.getItem(PLACE));}catch{/* The story begins. */}
    if(!kept||!(Real.now()-kept.began<LONGEST*1000)){
      // Another run is another story. Only the language stays.
      try{for(const store of [localStorage,sessionStorage])for(const name of Object.keys(store))if(name.startsWith(HUB+"-")&&name!==HUB+"-language")store.removeItem(name);}catch{/* Nothing was kept. */}
      kept={began:Real.now(),journal:[]};
    }
    const data=await (await native(`story/${language()}.json`)).json();
    Object.assign(story,{began:kept.began,docs:data.docs,waves:data.waves,assets:data.assets,following:data.following,known:data.known,targets:data.targets,say:data.say,defaults:data.defaults});
    const [year,month,day,hour,minute]=data.zero.split(/\D/).map(Number);
    story.zero=new Real(year,month-1,day,hour,minute).getTime()/1000;
    story.docs.look={choice:{}};
    story.length=data.story.steps.at(-1).t;
    clock();
    if(kept.journal.length)await more();
    const play={recording:data.story,own:{ids:new Map(),swaps:[]},next:0,begun:0};
    for(const name of data.busy)story.lanes.set(name,play);
    story.plays.push(play);
    offer(data.story.last,play.own);
    for(const [at,method,path,body] of kept.journal){
      advance(at);
      try{act(method,path,COPY(body));}catch{/* It was possible in the other language only. */}
    }
    story.journal=kept.journal;
    keep();
    advance(wall());
    setInterval(()=>{advance(wall());tell();},200);
  }
  function again(){
    try{sessionStorage.removeItem(PLACE);}catch{/* Nothing was kept. */}
    location.reload();
  }
  // Each import of targets.js gets a fresh list, also after removing or restoring a chat.
  globalThis.ALONE={open(){return ready=open();},more,again,told,language,missing:story.missing,story,parts:{begin,step,shown,mine},get targets(){return read("targets");},table:[{},{},{}],words:%WORDS%};
})();
