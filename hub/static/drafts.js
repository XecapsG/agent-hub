// What the owner has written and not sent yet. It stays in this browser, in the memory that outlives a reload, a closed window and a new
// version of the page, and goes nowhere else. Only its field removes it: once the server has taken the message, or when the owner empties it.
// Each window keeps its own, so two windows on one chat never overwrite each other. What a closed window left goes to the next one that opens.
import * as prompts from "./prompts.js";
const HUB=document.documentElement.dataset.hub,ROOT=HUB+"-unsent/",WINDOW=HUB+"-window";
const wait=ms=>new Promise(done=>setTimeout(done,ms)),parsed=line=>{try{return JSON.parse(line);}catch{return null;}};

let me="";  // The name of this window.
try{me=sessionStorage.getItem(WINDOW)||"";}catch{/* Private window: a new name each time. */}
const known=!!me;
me||=crypto.randomUUID();
const remember=()=>{try{sessionStorage.setItem(WINDOW,me);}catch{/* As above. */}};
remember();
// An open window holds a lock with its name. The browser frees it when the window is gone, however that ended.
const hold=name=>new Promise(done=>{
  navigator.locks.request(ROOT+name,{ifAvailable:true},lock=>{const ok=!!lock&&name===me;done(ok);return ok&&new Promise(()=>{});}).catch(()=>done(false));
});
// The names of the windows that are open at this moment.
const windows=async()=>new Set((await navigator.locks.query()).held.map(lock=>lock.name.slice(ROOT.length)));
// Resolves once the drafts of closed windows are here too. Nothing waits for it at the top of the file: older versions of Safari would start the other files too early.
let late=false,owned=false,timer;
const counted=(async()=>{
  if(!navigator.locks)return;
  // After a reload the page before may need a moment to go. A copied tab has the same name, and the first one keeps it.
  for(let n=0;!await hold(me);n++){
    if(late)return;
    if(known&&n<3){await wait(100);if(late)return;continue;}
    if(n>5)return;
    me=crypto.randomUUID();
    remember();
  }
  owned=true;
  return await windows();
})().catch(()=>{/* Only its own then. */}).finally(()=>clearTimeout(timer));
// The page waits for this, but not for ever.
export const ready=Promise.race([counted,new Promise(done=>{timer=setTimeout(()=>{
  late=true;
  if(known&&!owned){me=crypto.randomUUID();remember();if(navigator.locks)hold(me).catch(()=>{});}
  done();
},2000);})]).then(open=>{
  try{migrate();}catch{/* No session storage. */}
  if(open)try{inherit(open);}catch{/* Only its own then. */}
});

const full=new Map(),saved=new Map();  // Places whose words this browser did not take, and the last line it took.
export function kept(){for(const [place,value] of [...full])write(place,value);return !full.size;}
export function write(place,value){
  try{
    if(value==null)localStorage.removeItem(ROOT+me+"/"+place);
    else localStorage.setItem(ROOT+me+"/"+place,JSON.stringify({at:Date.now(),value}));
    full.delete(place);
    saved.set(place,value==null?"null":JSON.stringify(value));
    try{prior.get(place)?.();prior.delete(place);}catch{/* The old copy stays. */}
  }catch{if(value!=null||full.has(place)||saved.get(place)&&saved.get(place)!=='null')full.set(place,value);}
}
// Every stored draft as [key, window, place].
const stored=()=>Object.keys(localStorage).filter(key=>key.startsWith(ROOT)).map(key=>{const rest=key.slice(ROOT.length),cut=rest.indexOf("/");return [key,rest.slice(0,cut),rest.slice(cut+1)];});
// Once for each page, right after the windows were counted: a window that opens later must not lose its drafts to this one.
// For each place without a draft of its own this window takes the newest that a closed one left.
function inherit(open){
  const found=new Map(),own=new Set(stored().filter(([,owner])=>owner===me).map(([,,place])=>place));
  for(const [key,owner,place] of stored()){
    if(owner===me||open.has(owner)||own.has(place)||full.has(place))continue;
    const entry=parsed(localStorage.getItem(key));
    if(entry?.value!=null&&!(found.get(place)?.at>=entry.at))found.set(place,{...entry,key});
  }
  for(const [place,{value,key}] of found){write(place,value);if(full.has(place))full.delete(place);else localStorage.removeItem(key);}
}
// Sent or thrown away: then what closed windows left for the same place is old too, and must not come back after a reload.
export function forget(place){
  write(place,null);
  navigator.locks&&windows().then(open=>{
    for(const [key,owner,where] of stored())if(where===place&&owner!==me&&!open.has(owner)){
      const files=parsed(localStorage.getItem(key))?.value?.box;
      localStorage.removeItem(key);
      if(files)box("readwrite",all=>all.delete(files)).catch(()=>{/* Only room is lost. */});
    }
  }).catch(()=>{/* Then it comes back once more. */});
}
// Everything of this window below one name, as [place, value].
export function all(start){
  const here=new Map();
  try{
    for(const [key,owner,place] of stored())if(owner===me&&place.startsWith(start))here.set(place,parsed(localStorage.getItem(key))?.value);
  }catch{/* There may still be unsaved words below. */}
  for(const [place,value] of full)if(place.startsWith(start))here.set(place,value);
  return [...here].filter(([,value])=>value!=null);
}
export const read=place=>all(place).find(([name])=>name===place)?.[1]??null;

// Move old drafts only after this tab has its own name. Keep each original until write() succeeds, even after a quota error.
const prior=new Map();
function migrate(){
  const old=key=>sessionStorage.getItem(key),drop=key=>sessionStorage.removeItem(key);
  function move(place,value,done){
    if(read(place)!=null)return;
    prior.set(place,done);
    write(place,value);
  }
  for(const key of Object.keys(sessionStorage)){
    const chat=key.startsWith(HUB+"-draft-")&&!key.endsWith("-own")&&key.slice(HUB.length+7);
    if(chat)move("chat/"+chat,{own:parsed(old(key+"-own")),text:old(key),files:[]},()=>{drop(key);drop(key+"-own");});
  }
  const project=HUB+"-new-project",draft=parsed(old(project));
  if(draft)move("new-project",draft,()=>drop(project));
  const key=HUB+"-decide",rows=parsed(old(key));
  if(!Array.isArray(rows)||!rows.every(row=>Array.isArray(row)&&row.length===2))return;
  const left=new Map(rows);
  for(const [id,value] of rows)move("decide/"+id,value,()=>{
    left.delete(id);
    if(left.size)sessionStorage.setItem(key,JSON.stringify([...left]));
    else drop(key);
  });
}

// Attachments are too large for that memory. The browser's own database takes them, up to a limit. Of the others only the names stay.
const ROOM=64*1024*1024,OPEN=30000;
let shelf;
function base(){
  if(shelf)return shelf;
  const open=new Promise((done,fail)=>{
    let ended=false;
    const drop=()=>{if(shelf===open)shelf=null;};
    const stop=err=>{if(ended)return;ended=true;clearTimeout(clock);drop();fail(err);};
    const ask=indexedDB.open(HUB+"-unsent",1),clock=setTimeout(()=>stop(new DOMException("open timed out","AbortError")),OPEN);
    ask.onupgradeneeded=()=>ask.result.createObjectStore("files");
    ask.onsuccess=()=>{
      const db=ask.result;
      if(ended){try{db.close();}catch{}return;}
      ended=true;clearTimeout(clock);
      db.onclose=drop;db.onversionchange=()=>{drop();db.close();};done(db);
    };
    ask.onerror=()=>stop(ask.error);
    ask.onblocked=()=>stop(new DOMException("open blocked","AbortError"));
  });
  open.catch(()=>{if(shelf===open)shelf=null;});
  return shelf=open;
}
async function box(way,run,again=true){
  const open=base(),db=await open;
  try{
    return await new Promise((done,fail)=>{
      const work=db.transaction("files",way),ask=run(work.objectStore("files"));
      const clock=setTimeout(()=>{
        fail(new DOMException("transaction timed out","AbortError"));
        try{work.abort();}catch{}
      },OPEN);
      work.oncomplete=()=>{clearTimeout(clock);done(ask.result);};
      work.onabort=()=>{clearTimeout(clock);fail(work.error||ask.error||new DOMException("aborted","AbortError"));};
    });
  }catch(err){
    // WebKit drops the IndexedDB connection after sleep without always firing onclose first.
    if(err?.name==="QuotaExceededError")throw err;
    if(shelf===open)shelf=null;
    try{db.close();}catch{}
    if(!again)throw err;
    return box(way,run,false);
  }
}
const same=(a,b)=>a.name===b.name&&a.size===b.size;
// The picker keeps the File objects. Two different files can have the same name, size and date.
const sameFiles=(files,other)=>files.length===other?.length&&files.every((f,i)=>f===other[i]);

// The draft of one chat: its words, the owner's own words behind them, the number of a message that may have arrived already, and the attachments.
export function chatDraft(place,text,{number,images}){
  let id=crypto.randomUUID(),listed=[],storedFiles=null,coming=null,settled=false,turn=Promise.resolve(),failed=null,retryAt=0;  // `coming`: a draft whose files are still being read.
  function store(files){
    let room=ROOM;
    const take=files.filter(f=>f.size<=room&&(room-=f.size,true)),name=id;
    listed=files;
    storedFiles=null;
    turn=turn.then(()=>box("readwrite",all=>take.length?all.put(take,name):all.delete(name))).then(
      ()=>{if(listed===files){storedFiles=take;failed=null;}},
      ()=>{if(listed===files){listed=null;failed=files;retryAt=Date.now()+5000;}}
    );
  }
  function save(force=false){
    if(!settled)return;
    const files=images.list(),names=coming?coming.files:files.map(({name,size})=>({name,size})),own=prompts.tongueOf?.(text)?.kept;
    const line=JSON.stringify(text.value||names.length?{text:text.value,number:number.get(),files:names,
      ...names.length?{box:id,look:coming?coming.look:images.look()}:{},...own?{own}:{}}:null),list=files.filter(f=>f instanceof File);
    if(force===true||line!==saved.get(place)||full.has(place))write(place,JSON.parse(line));
    if(!coming&&!sameFiles(list,listed)&&(!sameFiles(list,failed)||force===true||Date.now()>=retryAt))store(list);
  }
  // A reload needs the whole tray in a completed transaction and its draft in this window.
  function filesKept(){
    if(!settled||coming)return false;
    save();
    if(full.has(place)||!sameFiles(images.list(),storedFiles))return false;
    try{return sessionStorage.getItem(WINDOW)===me&&JSON.stringify(read(place))===saved.get(place);}
    catch{return false;}
  }
  function fill(before){
    if(!before)return;
    number.set(before.number||"");
    if(before.files?.length){
      coming=before;
      id=before.box;
      images.expect(before.files,before.look);
      // A browser that never answers must not hold back the message for ever: then the page says that the files are gone.
      Promise.race([box("readonly",all=>all.get(id)),wait(OPEN)]).catch(()=>null).then(found=>{
        // A failed write can leave an older set of attachments under this key.
        const files=(found||[]).filter(f=>before.files.some(one=>same(f,one)));
        coming=null;
        listed=storedFiles=files;
        images.restore(files,before.files.filter(one=>!files.some(f=>same(f,one))));
      });
    }
    if(before.text){
      text.value=before.text;
      if(before.own)prompts.tongueOf?.(text)?.restore(JSON.stringify(before.own));
      text.dispatchEvent(new Event("input"));
    }
  }
  // Wait until this window has its own name, so a copied tab does not read or overwrite the first one's draft.
  ready.then(()=>{if(!text.value&&!coming&&!images.list().length)fill(read(place));settled=true;saved.delete(place);save();});
  addEventListener("pagehide",()=>save(true));
  return {save,filesKept,sent(){if(!settled)return;forget(place);saved.delete(place);save();}};
}

// A plain form: what stands in it comes back until it was sent.
export function formDraft(form,place){
  const before=read(place);
  for(const box of before?form.querySelectorAll("[type=checkbox][name]"):[])box.checked=box.name in before;
  for(const [name,value] of Object.entries(before||{}))if(form.elements[name])form.elements[name].value=value;
  form.addEventListener("input",()=>{
    const values=Object.fromEntries(new FormData(form));
    write(place,Object.values(values).some(v=>v.trim())?values:null);
  });
  return {found:!!before,sent:()=>forget(place)};
}
