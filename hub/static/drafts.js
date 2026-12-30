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
// A new tab can write before the lock list arrives. Only touch copies unchanged since we asked.
async function closed(place){
  const copies=stored().filter(([,owner,where])=>owner!==me&&(place===undefined||where===place))
    .map(([key,owner,where])=>({key,owner,where,line:localStorage.getItem(key)}));
  const open=new Set((await navigator.locks.query()).held.map(lock=>lock.name.slice(ROOT.length)));
  return copies.filter(copy=>!open.has(copy.owner));
}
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
  return await closed();
})().catch(()=>{/* Only its own then. */}).finally(()=>clearTimeout(timer));
// The page waits for this, but not for ever.
export const ready=Promise.race([counted,new Promise(done=>{timer=setTimeout(()=>{
  late=true;
  if(known&&!owned){me=crypto.randomUUID();remember();if(navigator.locks)hold(me).catch(()=>{});}
  done();
},2000);})]).then(copies=>{
  try{migrate();}catch{/* No session storage. */}
  if(copies)try{inherit(copies);}catch{/* Only its own then. */}
});

const full=new Map(),saved=new Map();  // Places whose words this browser did not take, and the last line it took.
export function kept(){for(const [place,value] of [...full])write(place,value);return !full.size;}
// Form values go straight to their controls. Keep cleanup history outside those values.
// Closed tabs share an order even if the device clock was set back between edits.
const ORDER=HUB+"-draft-order";
function nextStamp(){
  try{return Math.max(Date.now(),(Number(localStorage.getItem(ORDER))||0)+1);}
  catch{return Date.now();}
}
const OPENED=nextStamp(),formCopies=new Map();
export function write(place,value){
  try{
    if(value==null)localStorage.removeItem(ROOT+me+"/"+place);
    else{
      const at=nextStamp();
      localStorage.setItem(ROOT+me+"/"+place,JSON.stringify({at,value,older:formCopies.get(place)}));
      try{localStorage.setItem(ORDER,at);}catch{/* The draft itself fit. */}
    }
    if(place.startsWith("chat/"))try{sessionStorage.removeItem(ROOT+me+"/"+place);}catch{}
    full.delete(place);
    if(value==null&&!place.startsWith("chat/"))saved.delete(place);
    else saved.set(place,value==null?"null":JSON.stringify(value));
    try{prior.get(place)?.();prior.delete(place);}catch{/* The old copy stays. */}
  }catch{
    if(value!=null||full.has(place)||saved.get(place)&&saved.get(place)!=='null')full.set(place,value);
    // A full local store can still leave room in this tab. Keep the warning until the durable write succeeds.
    if(place.startsWith("chat/"))try{sessionStorage.setItem(ROOT+me+"/"+place,JSON.stringify(value));}catch{}
  }
}
// A quota error may have left this tab's only copy here.
function spare(place){
  if(place.startsWith("chat/"))try{return sessionStorage.getItem(ROOT+me+"/"+place);}catch{}
}
// Every stored draft as [key, window, place].
const stored=()=>Object.keys(localStorage).filter(key=>key.startsWith(ROOT)).map(key=>{const rest=key.slice(ROOT.length),cut=rest.indexOf("/");return [key,rest.slice(0,cut),rest.slice(cut+1)];});
// Once for each page, right after the windows were counted: a window that opens later must not lose its drafts to this one.
// For each place without a draft of its own this window takes the newest that a closed one left.
function inherit(copies){
  const found=new Map(),versions=new Map(),own=new Set(stored().filter(([,owner])=>owner===me).map(([,,place])=>place));
  for(const place of own){
    if(place.startsWith("chat/"))continue;
    const older=parsed(localStorage.getItem(ROOT+me+"/"+place))?.older;
    if(older)formCopies.set(place,older);
  }
  for(const {key,owner,where:place,line} of copies){
    if(own.has(place)||full.has(place)||spare(place)||line!==localStorage.getItem(key))continue;
    const entry=parsed(line);
    if(entry?.value==null)continue;
    if(!versions.has(place))versions.set(place,Object.create(null));
    versions.get(place)[owner]=entry.at;
    if(!(found.get(place)?.at>=entry.at))found.set(place,{...entry,key,owner});
  }
  for(const [place,{value,key,owner}] of found){
    // Only drafts passed over when choosing this one are older copies. A reload with its own draft chose none.
    const older=versions.get(place);
    delete older[owner];
    // Only identical plain drafts are copies. Keep other words, unconfirmed sends and file boxes.
    if(place.startsWith("chat/"))for(const other of Object.keys(older)){
      const prior=parsed(localStorage.getItem(ROOT+other+"/"+place))?.value;
      if(!prior||prior.number||prior.files?.length||prior.text!==value.text||JSON.stringify(prior.own)!==JSON.stringify(value.own))
        delete older[other];
    }
    if(Object.keys(older).length){
      if(!place.startsWith("chat/"))formCopies.set(place,older);
      else if(typeof value==="object")value.older=older;
    }
    write(place,value);
    if(full.has(place))full.delete(place);else localStorage.removeItem(key);
  }
}
// Sending a form clears only copies passed over during recovery. A draft in another
// open tab can predate this page and still be new to us when that tab closes.
export function forget(place,until=place.startsWith("chat/")?Infinity:OPENED,older=formCopies.get(place)){
  formCopies.delete(place);
  write(place,null);
  if(!older&&!place.startsWith("chat/"))return;
  navigator.locks&&closed(place).then(copies=>{
    for(const {key,owner,line} of copies){
      const entry=parsed(line);
      if(older&&(!Object.hasOwn(older,owner)||older[owner]!==entry?.at))continue;
      if(entry?.at>=until||line!==localStorage.getItem(key))continue;
      const files=entry?.value?.box;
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
    if(read(place)!=null||spare(place))return;
    prior.set(place,done);
    write(place,value);
  }
  // A project name can end in -own too. Only the old translation record has a list of pairs.
  const translation=key=>{
    const data=parsed(old(key));
    return Array.isArray(data?.pairs)?data:null;
  };
  for(const key of Object.keys(sessionStorage)){
    const chat=key.startsWith(HUB+"-draft-")&&key.slice(HUB.length+7);
    if(!chat||old(key)==null||key.endsWith("-own")&&translation(key))continue;
    const own=translation(key+"-own");
    move("chat/"+chat,{own,text:old(key),files:[]},()=>{drop(key);if(own)drop(key+"-own");});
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
export function chatDraft(place,text,{number,images,warn=()=>{}}){
  let id=crypto.randomUUID(),revision,listed=[],storedFiles=null,coming=null,settled=false,turn=Promise.resolve(),failed=null,retryAt=0;  // `coming`: a draft whose files are still being read.
  let older,risk="";
  const notice=()=>warn(full.has(place)?"text":risk);
  function store(files){
    let room=ROOM;
    const take=files.filter(f=>f.size<=room&&(room-=f.size,true)),name=id;
    // A failed replacement can leave a different file with the same name, size and date.
    // IndexedDB copies enumerable array properties along with the files.
    take.revision=revision=crypto.randomUUID();
    if(images.pick)take.picks=take.map(images.pick);
    risk=files.length?"saving":"";
    listed=files;
    storedFiles=null;
    turn=turn.then(()=>box("readwrite",all=>take.length?all.put(take,name):all.delete(name))).then(
      ()=>{
        if(listed!==files)return;
        storedFiles=take;failed=null;
        risk=take.length<files.length?"limit":"";
        notice();
      },
      error=>{
        if(listed!==files)return;
        listed=null;failed=files;retryAt=Date.now()+5000;
        risk=error.name==="QuotaExceededError"?"full":"files";
        notice();
      }
    );
  }
  function save(force=false){
    if(!settled)return;
    const files=images.list(),own=prompts.tongueOf?.(text)?.kept;
    const names=coming?coming.files:files.map(f=>f instanceof File?
      {...images.describe?.(f),name:f.name,size:f.size,pick:images.pick?.(f)}:f);
    const list=files.filter(f=>f instanceof File);
    if(!coming&&!sameFiles(list,listed)&&(!sameFiles(list,failed)||force===true||Date.now()>=retryAt))store(list);
    const line=JSON.stringify(text.value||names.length?{text:text.value,number:number.get(),files:names,older,
      ...names.length?{box:id,revision,look:coming?coming.look:images.look()}:{},...own?{own}:{}}:null);
    if(force===true||line!==saved.get(place)||full.has(place))write(place,JSON.parse(line));
    notice();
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
    older=before.older;
    number.set(before.number||"");
    if(before.files?.length){
      coming=before;
      id=before.box;revision=before.revision;
      images.expect(before.files,before.look);
      // A browser that never answers must not hold back the message for ever: then the page says that the files are gone.
      Promise.race([box("readonly",all=>all.get(id)),wait(OPEN)]).catch(()=>null).then(found=>{
        const missing=before.files.slice();
        // If the latest write failed, recover only unchanged picks from the previous transaction.
        const files=(found||[]).filter((f,i)=>{
          // A fresh upload after an accepted edit changes only the receipt, not this revision of the files.
          const index=missing.findIndex(one=>same(f,one)&&(found.revision===before.revision||
            one.pick&&one.pick===found.picks?.[i]));
          if(index<0)return false;
          images.remember?.(f,missing[index]);
          missing.splice(index,1);
          return true;
        });
        coming=null;
        listed=storedFiles=files;
        images.restore(files,missing);
      });
    }
    if(before.text){
      text.value=before.text;
      if(before.own)prompts.tongueOf?.(text)?.restore(JSON.stringify(before.own));
      text.dispatchEvent(new Event("input"));
    }
  }
  // Wait until this window has its own name, so a copied tab does not read or overwrite the first one's draft.
  ready.then(()=>{
    const backup=spare(place);
    if(!text.value&&!coming&&!images.list().length)fill(backup?parsed(backup):read(place));
    settled=true;saved.delete(place);save();
  });
  document.addEventListener?.("visibilitychange",()=>{if(document.hidden&&(failed||full.has(place)))save(true);});
  addEventListener("pagehide",()=>save(true));
  return {save,filesKept,sent(){
    if(!settled)return;
    if(older)forget(place,OPENED,older);
    older=undefined;
    saved.delete(place);
    save();
  }};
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
  // Keep the key with the exact draft until a reply arrives. An edit writes fresh fields above.
  function creationKey(){
    const fields=Object.fromEntries(new FormData(form));
    const {creationKey,...prior}=read(place)||{};
    if(creationKey&&JSON.stringify(prior)===JSON.stringify(fields))return creationKey;
    const key=crypto.randomUUID();
    write(place,{...fields,creationKey:key});
    return key;
  }
  return {found:!!before,creationKey,snapshot:()=>JSON.stringify(read(place)),sent:()=>forget(place)};
}
