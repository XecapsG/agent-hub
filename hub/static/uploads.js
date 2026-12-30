// Any file the owner attaches. Each one streams to the server right away and is sent as a reference.
import {english,say,tr} from "./lang.js";
// Without any progress for this long the connection is dead. The server may need a moment to store what has arrived.
const LIMIT=500*1024*1024,COUNT=10,STILL=25000,STORING=90000;
export const readable=size=>size>=1048576?(size/1048576).toFixed(1)+" MB":Math.max(1,Math.round(size/1024))+" KB";

export function uploads(transfer,changed,live){
  let items=[];
  const picks=new WeakMap(),tried=new WeakSet();
  function pick(file){
    if(!picks.has(file))picks.set(file,crypto.randomUUID());
    return picks.get(file);
  }
  function start(item){
    item.notice?.remove();
    item.error="";
    item.sent=0;
    item.phase="";
    item.cancel=new AbortController();
    const check=tried.has(item.file);
    tried.add(item.file);
    transfer(item.file,item.cancel.signal,(sent,phase="")=>{
      item.sent=sent;item.phase=phase;item.show?.();
    },pick(item.file),check).then(result=>{
      item.id=result.id;
      item.name=result.name;
      item.codex=result.codex;
    },err=>{
      if(!items.includes(item))return;
      const problem=err.name==="Error"&&err.message||tr`File upload unconfirmed. Check the attachment list.`;
      item.error=problem+(english?" ":"")+tr`Retry or remove this file before sending.`;
      // The tray is rebuilt on every change. Announce each failure only once.
      if(live){
        item.notice=document.createElement("div");
        item.notice.textContent=item.name+" "+item.error;
        live.append(item.notice);
      }
    }).finally(()=>{if(items.includes(item))changed();});
  }
  function row(item,locked){
    const box=document.createElement("div"),name=document.createElement("b"),note=document.createElement("small");
    const bar=document.createElement("progress"),remove=document.createElement("button");
    box.className="picked-file";
    if(item.error)box.dataset.failed="";
    name.textContent=item.name;
    name.title=item.file.name;
    bar.max=item.file.size;
    bar.hidden=!!(item.id||item.error);
    item.show=()=>{
      bar.value=item.sent;
      const delivery=item.codex==="text"?tr`Send will include readable text for Codex, up to 128 KiB total`:
        item.codex==="stored"?tr`File saved. Contents will not be sent. Attach a safe excerpt separately.`:"";
      const size=readable(item.file.size),percent=Math.floor(item.sent/item.file.size*100)+"%";
      const renamed=item.name!==item.file.name?tr`Name shortened or cleaned`:"";
      note.textContent=item.error||(item.id?[size,renamed,delivery].filter(Boolean).join(" · "):
        (item.phase||(item.sent===item.file.size?tr`Waiting for server confirmation…`:percent))+" · "+size);
    };
    item.show();
    remove.type="button";
    remove.textContent="×";
    remove.setAttribute("aria-label",tr`Remove ${item.name}`);
    remove.disabled=locked;
    remove.onclick=()=>{item.notice?.remove();item.cancel.abort();items=items.filter(i=>i!==item);changed();};
    box.append(name,note,bar);
    if(item.error){
      const again=document.createElement("button");
      again.type="button";
      again.textContent=tr`Retry`;
      again.disabled=locked;
      again.onclick=()=>{start(item);changed();};
      box.append(again);
    }
    box.append(remove);
    return box;
  }
  return {
    // Return why a file was left out, if any was.
    add(files){
      let problem="";
      for(const file of files){
        if(items.length>=COUNT){problem=tr`Limit of ${COUNT} files at once. Extras not added. Add in batches.`;break;}
        if(file.size>LIMIT){problem=tr`File over 500 MB. Not added. Choose a smaller file.`;continue;}
        if(!file.size){problem=tr`Empty file or folder skipped. Choose a file with content.`;continue;}
        if(items.some(i=>i.file===file))continue;
        const item={file,name:file.name};
        items.push(item);
        start(item);
      }
      changed();
      return problem;
    },
    pick,
    remember(file,key){if(key){picks.set(file,key);tried.add(file);}},
    rows:locked=>items.map(item=>row(item,locked)),
    has:()=>!!items.length,
    ready:()=>items.every(i=>i.id),
    busy:()=>items.some(i=>!i.id&&!i.error),
    ids:()=>items.map(i=>i.id),
    reupload(){
      for(const item of items)if(item.id){item.id="";picks.delete(item.file);tried.delete(item.file);start(item);}
      changed();
    },
    list:()=>items.map(i=>i.file),
    stop(){for(const item of items)if(!item.id&&!item.error)item.cancel.abort();},
    clear(){for(const item of items){item.notice?.remove();picks.delete(item.file);tried.delete(item.file);}items=[];}
  };
}

const pause=(ms,signal)=>new Promise(resolve=>{
  if(signal.aborted)return resolve();
  const done=()=>{clearTimeout(timer);signal.removeEventListener("abort",done);resolve();};
  const timer=setTimeout(done,ms);
  signal.addEventListener("abort",done,{once:true});
});

// fetch cannot report upload progress.
export function sender(target,ticket,renew,stopped=()=>false){
  const once=(file,signal,progress,pick,check)=>new Promise((resolve,reject)=>{
    // Taken away during a pause between two tries.
    if(signal.aborted)return reject(Error(tr`Cancelled`));
    const http=new XMLHttpRequest();
    http.open("POST","/controller/upload");
    // Keep the start of a long name and the extension, even with four-byte characters.
    const name=[...file.name];
    if(name.length>200)name.splice(180,name.length-200);
    if(check)http.setRequestHeader("X-Check","1");
    for(const [key,value] of Object.entries({"X-Hub":"1","Content-Type":"application/octet-stream",
      "X-Upload":pick,"X-Target":target,"X-Ticket":ticket(),"X-Name":encodeURIComponent(name.join(""))}))http.setRequestHeader(key,value);
    const lost=()=>reject(Object.assign(Error(tr`File upload unconfirmed. Check the attachment list.`),{lost:true}));
    let moved=performance.now(),sent=false;
    const watch=setInterval(()=>{if(performance.now()-moved>(sent?STORING:STILL)){lost();http.abort();}},2000);
    const abort=()=>http.abort();
    http.onloadend=()=>{clearInterval(watch);signal.removeEventListener("abort",abort);};
    if(!check)http.upload.onprogress=e=>{moved=performance.now();sent=e.loaded>=(e.total||file.size);progress(e.loaded);};
    http.onload=()=>{
      let data={};
      try{data=JSON.parse(http.responseText)??{};}catch{/* Not from the Hub. */}
      if(http.status===200 && check && data.missing===true)resolve(null);
      else if(http.status===200 && typeof data.id==="string" && /^[0-9a-f]{16}$/.test(data.id) &&
        typeof data.name==="string" && data.name && data.size===file.size)resolve(data);
      // An invalid reply needs a manual receipt check. Do not send the file again on a bad receipt.
      else reject(Object.assign(Error(say(data?.error,tr`File upload unconfirmed. Check the attachment list.`)),{status:http.status}));
    };
    http.onerror=lost;
    http.onabort=()=>signal.aborted?reject(Error(tr`Cancelled`)):lost();
    signal.addEventListener("abort",abort);
    try{http.send(check?new Blob():file);}catch(err){http.onloadend();throw err;}
  });
  return async(file,signal,progress,pick=crypto.randomUUID(),check=false)=>{
    for(let n=0;;n++){
      // Not connected just now. The page gets its ticket by itself.
      if(!ticket())progress(0,tr`Waiting for a connection…`);
      while(!ticket() && !signal.aborted && !stopped())await pause(1000,signal);
      if(signal.aborted)throw Error(tr`Cancelled`);
      if(stopped())throw Error(tr`File upload unconfirmed. Check the attachment list.`);
      const used=ticket();
      try{
        if(check){
          progress(0,tr`Waiting for server confirmation…`);
          const saved=await once(file,signal,progress,pick,true);
          if(saved)return saved;
        }
        progress(0);
        return await once(file,signal,progress,pick,false);
      }catch(err){
        // Ask for a new ticket on 409 or a reset; a phone that lost its network gets a moment to come back.
        if(err.status!==409&&!err.lost || n===3 || signal.aborted || stopped())throw err;
        // The last progress event can be lost with the reply.
        if(err.lost)check=true;
        progress(0,err.lost?tr`Connection lost, retrying…`:tr`Reconnecting…`);
        if(err.lost)await pause(2000*(n+1),signal);
        if(signal.aborted)throw Error(tr`Cancelled`);
        if(stopped())throw err;
        if(ticket()===used)await renew?.();
        if(signal.aborted)throw Error(tr`Cancelled`);
        if(stopped())throw err;
        if(err.status===409 && ticket()===used)await pause(1000,signal);
      }
    }
  };
}
