// Any file the owner attaches. Each one streams to the server right away and is sent as a reference.
import {english,say,tr} from "./lang.js";
// Without any progress for this long the connection is dead. The server may need a moment to store what has arrived.
const LIMIT=500*1024*1024,COUNT=10,STILL=25000,STORING=90000;
export const readable=size=>size>=1048576?(size/1048576).toFixed(1)+" MB":Math.max(1,Math.round(size/1024))+" KB";

export function uploads(transfer,changed,live){
  let items=[];
  function start(item){
    item.notice?.remove();
    item.error="";
    item.sent=0;
    item.cancel=new AbortController();
    transfer(item.file,item.cancel.signal,sent=>{item.sent=sent;item.show?.();}).then(result=>{
      item.id=result.id;
      item.name=result.name;
    },err=>{
      if(!items.includes(item))return;
      const problem=err.name==="Error"&&err.message||tr`Could not confirm the upload.`;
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
    name.title=item.name;
    bar.max=item.file.size;
    bar.hidden=!!(item.id||item.error);
    item.show=()=>{
      bar.value=item.sent;
      note.textContent=item.error||(item.id?readable(item.file.size):
        Math.floor(item.sent/item.file.size*100)+"% · "+readable(item.file.size));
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
        if(items.length>=COUNT){problem=tr`Up to ${COUNT} files at a time. The rest were not added.`;break;}
        if(file.size>LIMIT){problem=tr`“${file.name}” is over 500 MB and was not added.`;continue;}
        if(!file.size){problem=tr`“${file.name}” is an empty file or a folder. Please zip a folder first.`;continue;}
        if(items.some(i=>i.file===file))continue;
        const item={file,name:file.name};
        items.push(item);
        start(item);
      }
      changed();
      return problem;
    },
    rows:locked=>items.map(item=>row(item,locked)),
    has:()=>!!items.length,
    ready:()=>items.every(i=>i.id),
    busy:()=>items.some(i=>!i.id&&!i.error),
    ids:()=>items.map(i=>i.id),
    reupload(){
      for(const item of items)if(item.id){item.id="";start(item);}
      changed();
    },
    list:()=>items.map(i=>i.file),
    stop(){for(const item of items)if(!item.id&&!item.error)item.cancel.abort();},
    clear(){for(const item of items)item.notice?.remove();items=[];}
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
  const once=(file,signal,progress)=>new Promise((resolve,reject)=>{
    // Taken away during a pause between two tries.
    if(signal.aborted)return reject(Error(tr`Cancelled`));
    const http=new XMLHttpRequest();
    http.open("POST","/controller/upload");
    for(const [key,value] of Object.entries({"X-Hub":"1","Content-Type":"application/octet-stream",
      "X-Target":target,"X-Ticket":ticket(),"X-Name":encodeURIComponent([...file.name].slice(-200).join(""))}))http.setRequestHeader(key,value);
    const lost=()=>reject(Object.assign(Error(tr`Could not confirm the upload.`),{lost:true}));
    let moved=performance.now(),sent=false;
    const watch=setInterval(()=>{if(performance.now()-moved>(sent?STORING:STILL)){lost();http.abort();}},2000);
    const abort=()=>http.abort();
    http.onloadend=()=>{clearInterval(watch);signal.removeEventListener("abort",abort);};
    http.upload.onprogress=e=>{moved=performance.now();sent=e.loaded>=e.total;progress(e.loaded);};
    http.onload=()=>{
      let data={};
      try{data=JSON.parse(http.responseText)??{};}catch{/* Not from the Hub. */}
      if(http.status===200 && data.id)resolve(data);
      else reject(Object.assign(Error(say(data.error)||tr`Could not confirm the upload.`),{status:http.status}));
    };
    http.onerror=lost;
    http.onabort=()=>reject(Error(tr`Cancelled`));
    signal.addEventListener("abort",abort);
    try{http.send(file);}catch(err){http.onloadend();throw err;}
  });
  return async(file,signal,progress)=>{
    for(let n=0;;n++){
      // Not connected just now. The page gets its ticket by itself.
      while(!ticket() && !signal.aborted && !stopped())await pause(1000,signal);
      if(signal.aborted)throw Error(tr`Cancelled`);
      if(stopped())throw Error(tr`Could not confirm the upload.`);
      const used=ticket();
      try{return await once(file,signal,progress);}
      catch(err){
        // Ask for a new ticket on 409 or a reset; a phone that lost its network gets a moment to come back.
        if(err.status!==409&&!err.lost || n===3 || signal.aborted || stopped())throw err;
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
