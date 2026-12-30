// Pictures in a conversation: a small one in its message, the large one in a window of its own. Sound and film play in their message.
// The server makes the small one. The page asks for it with the key of the file, once the message comes near the view.
import {called,downloadName,say,tr} from "./lang.js";
const AT_ONCE=3,KEPT=120,WIDE=420,HIGH=260,AGAIN=[409,423,502,503];
const make=(tag,cls,...children)=>{const el=document.createElement(tag);if(cls)el.className=cls;el.append(...children);return el;};
const clamp=(n,low,high)=>Math.min(high,Math.max(low,n));
const NEXT="M9.5 5.5 16 12l-6.5 6.5",BACK="M14.5 5.5 8 12l6.5 6.5",SHUT="M6 6l12 12M18 6 6 18";
const sign=path=>{const box=make("span");box.innerHTML=`<svg class="i" aria-hidden="true" viewBox="0 0 24 24"><path d="${path}"/></svg>`;return box.firstChild;};

// Only one plays at a time, whichever chat it belongs to.
let playing=null;
function alone(media){
  if(playing!==media)playing?.pause();
  playing=media;
}

// `ask(file,signal,small)` brings a file, or null while there is no connection. `pill(file,label)` draws one without a picture.
export function thumbs(log,ask,pill){
  const got=new Map(),asking=new Map(),waiting=new WeakMap(),queue=new Set();
  let busy=0;
  const near=new IntersectionObserver(seen=>{
    for(const {target,isIntersecting} of seen)if(isIntersecting)queue.add(target);else queue.delete(target);
    next();
  },{root:log,rootMargin:"400px 0px"});
  // Whoever reads at the end stays there, and what is read does not move when something above it changes its height.
  function steady(el,change){
    const end=log.scrollHeight-log.scrollTop-log.clientHeight<80,tall=log.scrollHeight,above=el.getBoundingClientRect().bottom<log.getBoundingClientRect().top;
    change();
    if(end)log.scrollTop=log.scrollHeight;
    else if(above)log.scrollTop+=log.scrollHeight-tall;
  }
  // {url}, or {words} when there is no small picture: the pill, and why if the file itself is missing.
  async function bring(file){
    for(let n=0;;n++){
      try{
        const res=await ask(file,AbortSignal.timeout?.(90000),true);
        if(res?.ok)return {url:URL.createObjectURL(await res.blob())};
        if(res&&!AGAIN.includes(res.status))return {words:res.status===404?say((await res.json().catch(()=>({})))?.error,tr`File missing. Nothing opened. Reload the file list.`):""};
      }catch{/* A network change can also cut the body after the headers arrived. */}
      if(n===4)return {words:"",later:true};
      await new Promise(done=>setTimeout(done,1500*(n+1)));
    }
  }
  function small(file){
    if(got.has(file.id))return got.get(file.id);
    if(!asking.has(file.id))asking.set(file.id,bring(file).then(found=>{
      asking.delete(file.id);
      if(!found.later)got.set(file.id,found);
      if(got.size>KEPT){const [id,old]=got.entries().next().value;got.delete(id);if(old.url)URL.revokeObjectURL(old.url);}
      return found;
    }));
    return asking.get(file.id);
  }
  function next(){
    for(const el of queue){
      if(busy>=AT_ONCE)return;
      queue.delete(el);
      // Another page is open. It comes near again together with the conversation.
      if(!el.isConnected)continue;
      near.unobserve(el);
      const {file,show}=waiting.get(el);
      busy++;
      Promise.resolve(small(file)).then(show).finally(()=>{busy--;next();});
    }
  }
  function soon(el,file,show){
    const known=got.get(file.id);
    if(known)return show(known);
    waiting.set(el,{file,show});
    near.observe(el);
  }
  const shape=file=>file.width&&file.height?file.width/file.height:0;
  function lost(file,label,words){
    const el=pill(file,label);
    if(!words)return el;
    return make("span","cp-lost",el,make("span","cp-why",words));
  }
  // One picture. `ratio` is the shape of its place when several stand side by side.
  function tile(file,label,open,ratio=0){
    if(file.gone)return lost(file,label,tr`File missing. Nothing opened. Reload the file list.`);
    const img=new Image(),box=make("span","cp-box",img),el=make("button","chat-picture",box),name=called(label||file.name);
    el.type="button";
    el.title=name;
    el.setAttribute("aria-label",tr`${name}, click to enlarge`);
    el.onclick=open;
    img.alt="";
    if(name!==say("Picture"))el.append(make("span","cp-name",name));
    const place=(w,h)=>{
      const fit=Math.min(1,WIDE/w,HIGH/h);
      box.style.setProperty("--ratio",ratio||clamp(w/h,.3,5));
      if(!ratio)el.style.setProperty("--wide",Math.max(90,Math.round(w*fit))+"px");
    };
    place(file.width||320,file.height||240);
    if(got.get(file.id)?.url)el.dataset.shown="";
    const fail=words=>{if(el.parentNode)steady(el,()=>el.replaceWith(lost(file,label,words)));else el.dataset.lost=words;};
    soon(el,file,found=>{
      if(!found.url)return el.isConnected?fail(found.words):queueMicrotask(()=>fail(found.words));
      img.onload=()=>{
        el.dataset.shown="";
        // The list did not know its size, or it was another one.
        if(!ratio&&Math.abs(img.naturalWidth/img.naturalHeight/(shape(file)||9)-1)>.04)steady(el,()=>place(file.width||img.naturalWidth,file.width?file.width*img.naturalHeight/img.naturalWidth:img.naturalHeight));
      };
      img.onerror=()=>{
        if(got.get(file.id)===found){
          URL.revokeObjectURL(found.url);
          got.set(file.id,{words:""});
        }
        fail("");
      };
      img.src=found.url;
    });
    return el;
  }
  // Several pictures share one shape near their own, so none is cut and the row stays even.
  function row(items){
    if(items.length===1)return make("div","chat-pictures one",tile(...items[0]));
    const known=items.map(([file])=>shape(file)).filter(Boolean),mean=known.length?Math.exp(known.reduce((sum,r)=>sum+Math.log(r),0)/known.length):4/3;
    const ratio=clamp(mean,.5,1.9),pair=items.length===2||items.length===4,el=make("div","chat-pictures",...items.map(item=>tile(...item,ratio)));
    el.dataset.count=pair?"even":"many";
    el.style.setProperty("--cell",Math.round(Math.min(pair?265:200,HIGH*ratio))+"px");
    return el;
  }
  // In front of a name in a sentence. The mark keeps the place, and stays when there is no picture.
  function tiny(file,mark){
    const el=make("span","cp-tiny",mark);
    if(!file.gone)soon(el,file,({url})=>{
      if(!url)return;
      const img=new Image();
      img.alt="";
      img.onload=()=>el.replaceChildren(img);
      img.src=url;
    });
    return el;
  }
  // A sound or a film. The same player stays for the same file, so a message that is drawn again does not stop it: a browser
  // only pauses what is still out of the page after the change.
  const players=new Map(),close=new IntersectionObserver(seen=>{
    for(const {target,isIntersecting} of seen)if(isIntersecting){close.unobserve(target);players.get(target.dataset.file)?.start();}
  },{root:log,rootMargin:"400px 0px"});
  const mute=(name,words)=>make("span","cp-lost",make("span","cp-name",name),make("span","cp-why",words));
  function player(file,label){
    const name=label&&label!==file.name?label+" · "+file.name:file.name;
    if(!file.src)return mute(name,file.gone?tr`File missing. Nothing opened. Reload the file list.`:tr`Format unsupported or file over 400 MB. Playback skipped. Download to view.`);
    const known=players.get(file.id);
    if(known?.src===file.src)return known.el;
    const media=document.createElement(file.play),el=make("span","chat-player "+file.play,make("span","cp-play",media),make("span","cp-line",make("span","cp-name",name)));
    const save=make("a","cp-save",tr`Download`);
    save.href=file.src;
    save.download=downloadName(file.name);
    save.setAttribute("aria-label",tr`Download`+" "+file.name);
    el.lastChild.append(save);
    let tries=0;
    el.dataset.file=file.id;
    media.controls=true;
    media.preload="metadata";
    media.setAttribute("playsinline","");
    media.setAttribute("aria-label",name);
    media.onplay=()=>alone(media);
    media.onplaying=()=>{tries=0;};
    media.onloadedmetadata=()=>{
      if(media.videoWidth)steady(el,()=>el.style.setProperty("--ratio",clamp(media.videoWidth/media.videoHeight,.3,5)));
    };
    // The element does not say why. A server that is away for a moment gets another try, and the place in the film is kept.
    media.onerror=async()=>{
      const res=await fetch(file.src,{headers:{Range:"bytes=0-0"}}).catch(()=>null);
      if(res&&!AGAIN.includes(res.status)&&(!res.ok||tries>1)){
        const lost=mute(name,res.ok?tr`Browser cannot play this file. File unchanged. Download to view.`:say((await res.json().catch(()=>({})))?.error,tr`File missing. Nothing opened. Reload the file list.`));
        // An unsupported codec still leaves a file the owner can save.
        if(res.ok)lost.append(save);
        entry.el=lost;
        if(el.parentNode)steady(el,()=>el.replaceWith(lost));
      }else setTimeout(()=>close.observe(el),Math.min(15000,1500*++tries));
    };
    const entry={src:file.src,el,start(){
      if(!media.src){media.src=file.src;return;}
      const at=media.currentTime;
      media.load();
      media.currentTime=at;
    }};
    if(players.size>=KEPT)for(const [id,old] of players)if(!old.el.isConnected)players.delete(id);
    players.set(file.id,entry);
    close.observe(el);
    return el;
  }
  return {tile,row,tiny,player,known:file=>got.get(file.id)?.url||""};
}

// The large picture: as large as the window allows. A click beside it, Esc or the cross closes it, the arrows go through the message.
export function showPictures(all,start,ask,known){
  const dialog=make("dialog","media-preview picture"),title=make("strong","fade"),count=make("span","mp-count"),save=make("a","mp-save",tr`Download`),close=make("button","mp-close",sign(SHUT));
  const img=new Image(),line=make("p","mp-say"),stage=make("div","mp-stage",img,line),urls=new Map(),exts=new Map();
  let at=start,cancel;
  close.type="button";close.title=tr`Close`;close.setAttribute("aria-label",tr`Close`);
  line.setAttribute("role","status");
  dialog.append(make("div","row",title,count,save,close),stage);
  async function go(to){
    at=(to+all.length)%all.length;
    const mine=at,{file,label}=all[at],name=called(label||file.name);
    cancel?.abort();cancel=new AbortController();
    const {signal}=cancel;
    title.textContent=img.alt=name;
    dialog.setAttribute("aria-label",name);
    count.textContent=all.length>1?`${at+1} / ${all.length}`:"";
    save.hidden=true;
    // The small one stands in until the large one is here.
    const before=urls.get(at)||known(file);
    img.hidden=!before;
    if(before)img.src=before;
    img.classList.toggle("rough",!urls.has(at));
    if(file.width){img.width=file.width;img.height=file.height;}else{img.removeAttribute("width");img.removeAttribute("height");}
    line.textContent=before?"":tr`Loading…`;
    if(!urls.has(at)){
      let problem=tr`Image unreadable. Nothing shown. Reload the page.`;
      try{
        const data=await ask(file,signal);
        if(signal.aborted||!dialog.open)return;
        if(data?.type?.startsWith("image/")&&data.size){urls.set(mine,URL.createObjectURL(data));exts.set(mine,data.type.split(";")[0].trim().split("/")[1]||"png");}
        else problem=say(data?.error,problem);
      }catch{if(signal.aborted||!dialog.open)return;}
      if(!urls.has(mine)){img.hidden=true;line.textContent=problem;return;}
    }
    img.onload=()=>{img.classList.remove("rough");};
    img.src=urls.get(mine);
    img.hidden=false;
    line.textContent="";
    save.href=urls.get(mine);
    save.download=file.link||file.upload?downloadName(file.name):name+"."+(exts.get(mine)||"png");
    save.hidden=false;
  }
  if(all.length>1)for(const [step,path,name] of [[-1,BACK,tr`Previous`],[1,NEXT,tr`Next`]]){
    const b=make("button","mp-step",sign(path));
    b.type="button";b.title=name;b.dataset.step=step;b.setAttribute("aria-label",name);
    b.onclick=()=>go(at+step);
    stage.append(b);
  }
  close.onclick=()=>dialog.close();
  dialog.onclick=e=>{if(e.target===dialog||e.target===stage||e.target===line)dialog.close();};
  dialog.onkeydown=e=>{
    const step={ArrowLeft:-1,ArrowRight:1}[e.key];
    if(!step||all.length<2||e.target.closest("textarea,input"))return;
    e.preventDefault();go(at+step);
  };
  dialog.onclose=()=>{cancel?.abort();for(const url of urls.values())URL.revokeObjectURL(url);dialog.remove();};
  document.body.append(dialog);
  dialog.showModal();
  return go(at);
}
