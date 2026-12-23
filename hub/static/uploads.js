// Any file the owner attaches. Each one streams to the server right away and is sent as a reference.
import {say,tr} from "./lang.js";
const LIMIT=500*1024*1024,COUNT=10;
export const readable=size=>size>=1048576?(size/1048576).toFixed(1)+" MB":Math.max(1,Math.round(size/1024))+" KB";

export function uploads(transfer,changed){
  let items=[];
  function start(item){
    item.error="";
    item.sent=0;
    item.cancel=new AbortController();
    transfer(item.file,item.cancel.signal,sent=>{item.sent=sent;item.show?.();}).then(result=>{
      item.id=result.id;
      item.name=result.name;
    },err=>{item.error=err.message||tr`Not uploaded`;}).finally(()=>{if(items.includes(item))changed();});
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
    remove.onclick=()=>{item.cancel.abort();items=items.filter(i=>i!==item);changed();};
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
        if(items.some(i=>i.file.name===file.name && i.file.size===file.size && i.file.lastModified===file.lastModified))continue;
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
    ids:()=>items.map(i=>i.id),
    clear(){items=[];}
  };
}

// fetch cannot report upload progress.
export function sender(target,ticket){
  const once=(file,signal,progress)=>new Promise((resolve,reject)=>{
    const http=new XMLHttpRequest();
    http.open("POST","/controller/upload");
    for(const [key,value] of Object.entries({"X-Hub":"1","Content-Type":"application/octet-stream",
      "X-Target":target,"X-Ticket":ticket(),"X-Name":encodeURIComponent(file.name.slice(-200))}))http.setRequestHeader(key,value);
    http.upload.onprogress=e=>progress(e.loaded);
    http.onload=()=>{
      let data={};
      try{data=JSON.parse(http.responseText);}catch{/* Not from the Hub. */}
      if(http.status===200 && data.id)resolve(data);
      else reject(Object.assign(Error(say(data.error)||tr`Not uploaded. Please try again.`),{status:http.status}));
    };
    http.onerror=()=>reject(Error(tr`The network dropped. Please try again.`));
    http.onabort=()=>reject(Error(tr`Cancelled`));
    signal.addEventListener("abort",()=>http.abort());
    http.send(file);
  });
  return async(file,signal,progress)=>{
    for(let n=0;;n++){
      try{return await once(file,signal,progress);}
      catch(err){
        // The page renews its ticket by itself. Give it a moment.
        if(err.status!==409 || n===3 || signal.aborted)throw err;
        await new Promise(resolve=>setTimeout(resolve,1000));
      }
    }
  };
}
