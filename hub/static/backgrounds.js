// Workspace background pictures.
import {say,tr} from "./lang.js";
import {esc} from "./ui.js";
import {through} from "./glass.js";
import {index,look,onLook,save,startLook,usual} from "./look.js";
import {allowed,moving} from "./motion.js";
import {askFilms,onSun,small,sunny,wantsFilms} from "./phone.js";

const NONE="none",HOUR=3600000;
// In bright light: how much of the picture is left, and how clear a pane may be at most.
const DARK=.16,SOLID=15;
let timer=0,noted=0;
const groups=[tr`Landscapes`,tr`Group pictures`,"Claude","ChatGPT","Gemini","Grok","DeepSeek"];
const wall=document.querySelector("#wall"),page=document.documentElement;
let spaces=[],space="",place="",ready=false,drawn="",shown=null,strong=1,turn=0,width=innerWidth,tall=upright(),touched=Date.now(),section=null;

function upright(){return matchMedia("(orientation:portrait)").matches;}
function today(){const d=new Date();return Math.floor((d-d.getTimezoneOffset()*60000)/(24*HOUR));}
const find=id=>index.pictures.find(p=>p.id===id);
const file=(p,key,small="")=>`/img/bg/${p.id}-${key}${small}.webp?v=${p[key].v}`;
// What moves over the still: a film, for a scene with people also its acts, or the program of a live one. index.json names the files.
function loop(p,key){
  const film=look.motion&&p?.[key].video;
  if(!film?.file)return null;
  return {file:"/films/"+film.file,acts:Object.entries(film.acts||{}).map(([name,act])=>({name,file:"/films/"+act,...p.acts[name]}))};
}
const word=p=>{const film=p[shape(p)].video;return !film?"":film.file?.endsWith(".js")?(" · "+tr`looks at you`):p.acts?(" · "+tr`moves`):(" · "+tr`animated`);};
const shape=p=>tall?(p.p?"p":"l"):(p.l?"l":"p");
// Share of the cut-off part that goes to the left or the top, so the faces stay in the middle of a preview.
const aim=(whole,part,at)=>(whole>part?100*Math.min(1,Math.max(0,(at/100*whole-part/2)/(whole-part))):50)+"%";
const group=p=>p.who.length>1?tr`Group pictures`:p.who[0]||tr`Landscapes`;

const left=()=>index.pictures.filter(p=>!look.gone[p.id]);
function download(p){
  const a=document.createElement("a");
  a.href=file(p,shape(p));
  a.download=say(p.title).replace(/[\\/:*?"<>|]+/g," ").trim()+".webp";
  a.click();
}
// A picture of the owner's own is made ready here. So nothing else of the original leaves the browser, such as where it was taken.
const MOST=40*2**20,ONCE=10,LEAST=800;
function painted(source,width,height){
  const canvas=document.createElement("canvas"),pen=(canvas.width=width,canvas.height=height,canvas.getContext("2d"));
  pen.imageSmoothingQuality="high";
  pen.drawImage(source,0,0,width,height);
  return canvas;
}
const text=bytes=>{let s="";for(let n=0;n<bytes.length;n+=8192)s+=String.fromCharCode(...bytes.subarray(n,n+8192));return btoa(s);};
async function webp(source,long){
  const by=Math.min(1,long/Math.max(source.width,source.height)),side=n=>Math.max(1,Math.round(n*by));
  const blob=await new Promise(done=>painted(source,side(source.width),side(source.height)).toBlob(done,"image/webp",.86));
  if(blob?.type!=="image/webp")throw new Error(tr`This browser cannot make WebP. Please upload with Chrome, Edge or Firefox.`);
  return text(new Uint8Array(await blob.arrayBuffer()));
}
async function upload(picked){
  if(picked.size>MOST)throw new Error(tr`larger than 40 MB`);
  const source=await createImageBitmap(picked).catch(()=>null);
  if(!source)throw new Error(tr`this picture does not open`);
  try{
    if(Math.max(source.width,source.height)<LEAST)throw new Error(tr`too small, the long side needs at least 800 pixels`);
    const spots=painted(source,60,60).getContext("2d").getImageData(0,0,60,60).data.filter((_,n)=>n%4<3);
    const body={title:picked.name.replace(/\.[^.]*$/,""),large:await webp(source,2560),small:await webp(source,480),raw:text(spots)};
    const res=await fetch("/controller/wallpaper",{method:"POST",headers:{"Content-Type":"application/json","X-Hub":"1"},body:JSON.stringify(body)}).catch(()=>null);
    const answer=await res?.json().catch(()=>null);
    if(!res?.ok||!answer?.picture)throw new Error(say(answer?.error)||tr`it was not uploaded, please try again`);
    return answer.picture;
  }finally{source.close();}
}
// The picture at this place of the whole list, or the next one that is not deleted. So a deletion never moves the others.
function next(at){
  const all=index.pictures;
  for(let n=0;n<all.length;n++){
    const p=all[(at+n)%all.length];
    if(!look.gone[p.id])return p.id;
  }
  return NONE;
}
function choice(s){
  const all=index.pictures,pick=look.picks[s];
  if(!all.length)return NONE;
  // A picture picked by hand holds until the next day when the daily change is on.
  if(pick&&find(pick.id)&&!look.gone[pick.id]&&(!look.daily||pick.day===today()))return pick.id;
  if(look.daily)return next(today()+Math.round(Math.max(0,spaces.indexOf(s))*all.length/spaces.length));
  return next(Math.max(0,all.findIndex(p=>p.id===index.defaults[s])));
}
// A conversation or page with a picture of its own keeps it, whatever the workspace changes to. If that picture is deleted, the
// workspace's comes back.
const own=at=>at&&find(look.rooms[at])&&!look.gone[look.rooms[at]]?look.rooms[at]:"";
const current=(s,at)=>own(at)||choice(s);
function light(){
  wall.style.setProperty("--lit",((.2+.8*look.shine/100)*strong).toFixed(3));
  page.style.setProperty("--clear",sunny()?Math.min(look.open,SOLID):look.open);
  if(sunny())wall.style.setProperty("--lit",DARK);
}
// The panes are equally thin over every picture. Words and surfaces bring their own ground, as dark as the brightest place they can
// stand on needs, also at full brightness. The limit is the brightest ground for grey notes and links. All surfaces share one ground.
function measure(){
  const p=find(drawn.split("/")[0]);
  if(!p||!shown)return;
  const own=p[shape(p)],film=loop(p,shape(p))?Math.min(1,own.video.dim/own.dim):1,style=getComputedStyle(page),at=getComputedStyle(wall,"::before");
  const reach=parseFloat(style.getPropertyValue("--reach")),below=parseFloat(style.getPropertyValue("--bar"));
  const tint=[1,3,5].map(n=>parseInt((p.palette?.surface||"#12122c").slice(n,n+2),16)*.9);
  const {share,strong:most}=through(shown,...at.backgroundSize.split(" ").map(parseFloat),...at.backgroundPosition.split(" ").map(parseFloat),p.own);
  strong=most;
  const parts={box:{limit:.055},chat:{to:tall?innerWidth:reach,below,limit:.09},page:{below,limit:.08}};
  for(const [name,part] of Object.entries(parts))page.style.setProperty("--need-"+name,(share({...part,tint})*film).toFixed(3));
  light();
}
// How tall a line of this font is for its size. The grounds of two lines then meet in the middle between them.
function lines(){
  const word=wall.appendChild(document.createElement("span"));
  word.textContent=tr`A`;
  page.style.setProperty("--tall",(word.getBoundingClientRect().height/parseFloat(getComputedStyle(word).fontSize)).toFixed(3));
  word.remove();
}
async function draw(){
  if(!space||!ready&&!index.pictures.length)return;
  const id=current(space,place),p=find(id),key=p&&shape(p),next=p?id+"/"+key+"/"+p[key].v:NONE;
  const mode=!p?NONE:key===(tall?"p":"l")?"full":tall?"top":"side";
  const n=++turn;
  if(next===drawn){wall.dataset.art=mode;wall.classList.remove("art-change");measure();moving(loop(p,key));return;}
  let image=null;
  if(p){
    // Kept, so the style below finds the picture in memory instead of asking for it again.
    image=new Image();
    image.src=file(p,key);
    try{await image.decode();}catch{
      // A change that this one has overtaken may have hidden the old picture already.
      if(n===turn){wall.classList.remove("art-change");if(!drawn)wall.dataset.art=NONE;}
      return;
    }
    if(n!==turn)return;
  }
  if(drawn){
    wall.classList.add("art-change");
    await new Promise(done=>setTimeout(done,220));
    if(n!==turn)return;
  }
  drawn=next;shown=image;
  // The colours of the picture, for panels that want to match it. Nothing is set without a picture.
  for(const part of ["surface","glow"]){
    if(p?.palette)page.style.setProperty("--art-"+part,p.palette[part]);
    else page.style.removeProperty("--art-"+part);
  }
  if(p){
    wall.style.setProperty("--picture",`url("${file(p,key)}")`);
    wall.style.setProperty("--x",p[key].x/100);
    wall.style.setProperty("--y",p[key].y/100);
    wall.style.setProperty("--ratio",p[key].ratio);
  }
  // A picture without a file for this screen shape keeps its own shape and fades out at the edge.
  wall.dataset.art=mode;
  measure();
  moving(loop(p,key));
  wall.classList.remove("art-change");
}

// Called on every page change. Only another workspace or a page with its own picture brings another one, so a new day never changes
// it in use. at names a conversation or page of the list, and is empty on a general page.
export function background(s,at=""){
  if(s===space&&own(at)===own(place)){place=at;return;}
  space=s;place=at;
  draw();
}
export function startBackgrounds(list){
  spaces=list;
  lines();
  onSun(light);
  onLook(()=>{draw();if(section?.isConnected)section.sync();});
  // What this browser remembers is drawn at once. The server's answer may still change it.
  startLook().finally(()=>{ready=true;draw();});
  for(const kind of ["pointerdown","pointermove","wheel","keydown","touchmove"])addEventListener(kind,()=>{touched=Date.now();},{passive:true});
  // An on-screen keyboard changes the height only, so only a new width counts as turning the screen.
  addEventListener("resize",()=>{if(innerWidth!==width){width=innerWidth;if(tall!==upright()){tall=!tall;draw();}}clearTimeout(timer);timer=setTimeout(measure,300);});
  // The daily picture changes while nobody looks: on a hidden page, or after an hour without input.
  document.addEventListener("visibilitychange",()=>{if(document.hidden&&look.daily)draw();});
  setInterval(()=>{if(look.daily&&Date.now()-touched>HOUR)draw();},10*60000);
}

function enlarge(id,use){
  const box=document.createElement("dialog"),all=left();
  if(!all.length)return;
  let at=all.findIndex(p=>p.id===id);
  box.className="art-viewer";
  box.innerHTML=`<img alt=""><div class="row"><button type="button" data-step="-1">${tr`← Previous`}</button><strong></strong>
    <button type="button" class="soft" data-use>${tr`Use this one`}</button><button type="button" data-save>${tr`Download`}</button><button type="button" data-step="1">${tr`Next →`}</button><button type="button" data-shut>${tr`Close`}</button></div>`;
  const show=step=>{
    at=(at+step+all.length)%all.length;
    const p=all[at];
    box.querySelector("img").src=file(p,shape(p));
    box.querySelector("img").alt=box.querySelector("strong").textContent=say(p.title);
  };
  box.onclick=e=>{
    const b=e.target.closest("button");
    if(b?.dataset.step)show(Number(b.dataset.step));
    else if(b&&"use" in b.dataset){use(all[at].id);box.close();}
    else if(b&&"save" in b.dataset)download(all[at]);
    else box.close();
  };
  box.onkeydown=e=>{
    const step={ArrowLeft:-1,ArrowRight:1}[e.key];
    if(step){e.preventDefault();show(step);}
  };
  box.onclose=()=>box.remove();
  document.body.append(box);
  show(0);
  box.showModal();
}

// The section in the settings dialog.
export function backgroundPanel(s,name){
  const root=document.createElement("section"),all=index.pictures,at=place;
  // Where a tap puts the picture: here, in the workspace, or everywhere.
  let scope=at&&(own(at)||at!=="chat/"+s)?"here":"space";
  root.id="backgrounds";
  root.className=tall?"":"art-wide";
  if(!all.length){
    root.innerHTML=`<h2>${tr`Wallpaper`} · ${esc(name)}</h2><p>${tr`The list of pictures did not load. Please refresh the page.`}</p>`;
    return root;
  }
  const tile=p=>`<div class="art-tile"><button type="button" data-id="${esc(p.id)}" title="${tr`Use this one`}"><img loading="lazy" alt="" src="${file(p,shape(p),"-small")}"><span>${esc(say(p.title))}${word(p)}</span></button>
    <button type="button" class="art-open" data-open="${esc(p.id)}" aria-label="${tr`See full size: ${esc(say(p.title))}`}" title="${tr`See full size`}"><svg class="i" viewBox="0 0 24 24"><path d="M4.5 9.5v-3a2 2 0 0 1 2-2h3m5 0h3a2 2 0 0 1 2 2v3m0 5v3a2 2 0 0 1-2 2h-3m-5 0h-3a2 2 0 0 1-2-2v-3"/></svg></button>
    <button type="button" class="art-drop" data-drop="${esc(p.id)}" aria-label="${tr`Delete: ${esc(say(p.title))}`}" title="${tr`Delete`}"><svg class="i" viewBox="0 0 24 24"><path d="M5 7.5h14m-9 0v-2h4v2m-7.5 0 .8 11h9.4l.8-11m-6 3.5v4.5m3-4.5v4.5"/></svg></button>
    <button type="button" class="art-save" data-save="${esc(p.id)}" aria-label="${tr`Download: ${esc(say(p.title))}`}" title="${tr`Download`}"><svg class="i" viewBox="0 0 24 24"><path d="M12 4.5v10m-4-3.8 4 4 4-4M5.5 19.5h13"/></svg></button></div>`;
  // Own pictures stand first in their group, the newest before the others.
  const sorted=list=>[...list.filter(p=>p.own).reverse(),...list.filter(p=>!p.own)];
  const heading=g=>`<h3>${g}${g===groups[0]&&index.add?`<button type="button" class="soft art-add" data-act="add">${tr`Upload`}</button><input type="file" accept="image/png,image/jpeg,image/webp,image/avif" multiple hidden>`:""}</h3>`;
  root.innerHTML=`<div class="art-scope"><span>${tr`Apply to`}</span><div class="look-tabs" role="group" aria-label="${tr`Apply to`}">${at?`<button type="button" data-scope="here">${tr`This chat`}</button>`:""}<button type="button" data-scope="space">${tr`All of ${esc(name)}`}</button><button type="button" data-scope="all">${tr`Everywhere`}</button></div></div>
    <small class="art-over" hidden>${tr`A new picture replaces the ones chosen for single workspaces and chats. You can’t undo this.`}</small>
    <div class="row art-actions"><button type="button" class="soft" data-act="follow">${tr`Same as the project`}</button><button type="button" class="soft" data-act="other">${tr`Another wallpaper`}</button><button type="button" class="soft" data-act="open">${tr`See full size`}</button></div>
    <label class="art-daily"><input type="checkbox">${tr`New wallpaper every day`}<small>${tr`It never changes while you are working. One you pick yourself stays until the next day. One picked for a single chat stays for good.`}</small></label>
    ${all.some(p=>p.p?.video||p.l?.video)?`<label class="art-motion"><input type="checkbox">${tr`Animated wallpaper`}<small>${allowed()?tr`Pictures with an animated version move slowly, and stop when you leave the page.`:tr`This device asks for less motion, so only still pictures are shown.`}</small></label>${small()?`<label class="art-films"><input type="checkbox" data-films>${tr`Also on mobile data and slow networks`}<small>${tr`One film is 5 to 15 MB. Unless this is on, this device shows only still pictures and a still character there.`}</small></label>`:""}`:""}
    <label class="art-light"><span>${tr`Brightness`}</span><input type="range" min="0" max="100" step="5" data-part="shine" aria-label="${tr`Wallpaper brightness`}"></label>
    <label class="art-light"><span>${tr`Transparency`}</span><input type="range" min="0" max="100" data-part="open" aria-label="${tr`Interface transparency`}"><output></output><button type="button" class="soft" data-act="usual">${tr`Reset`}</button>
      <small>${tr`0 is solid, 100 leaves only the wallpaper. The default is ${usual.open}. Beyond that, text gets harder to read.`}</small></label>
    ${groups.map(g=>[g,all.filter(p=>group(p)===g)]).filter(([g,list])=>list.length||g===groups[0]&&index.add).map(([g,list])=>heading(g)+`<div class="art-grid">${sorted(list).map(tile).join("")}</div>`).join("")}
    <details class="art-gone"><summary></summary><div class="art-grid"></div></details><p class="art-note" role="status"></p>`;
  const frame=b=>{
    const p=find(b.dataset.id),{x,y,ratio}=p[shape(p)],part=tall?3/5:3/2;
    b.firstElementChild.style.objectPosition=aim(ratio,part,x)+" "+aim(1/ratio,1/part,y);
  };
  root.querySelectorAll(".art-tile [data-id]").forEach(frame);
  const daily=root.querySelector(".art-daily input"),motion=root.querySelector(".art-motion input"),films=root.querySelector("[data-films]"),sliders=root.querySelectorAll("[type=range]"),number=root.querySelector("output"),back=root.querySelector("[data-act=usual]");
  const count=()=>{number.value=look.open;back.style.visibility=look.open===usual.open?"hidden":"";};
  const bin=root.querySelector(".art-gone"),note=root.querySelector(".art-note");
  const tell=(html,stays=9000)=>{
    clearTimeout(noted);
    note.innerHTML=html;
    if(stays)noted=setTimeout(()=>note.replaceChildren(),stays);
  };
  // Tiles of deleted pictures stay in the page, hidden, so nothing jumps and an undo puts them back in their place.
  let binned=null;
  const sort=()=>{
    const gone=all.filter(p=>look.gone[p.id]),ids=gone.map(p=>p.id).join();
    if(binned===ids)return;
    binned=ids;
    for(const b of root.querySelectorAll("[data-drop]"))b.parentElement.hidden=!!look.gone[b.dataset.drop];
    for(const g of root.querySelectorAll("h3")){
      const empty=g.nextElementSibling.hidden=!g.nextElementSibling.querySelector(".art-tile:not([hidden])");
      g.hidden=empty&&!g.firstElementChild;
    }
    bin.hidden=!gone.length;
    bin.firstElementChild.textContent=tr`${gone.length} deleted`;
    bin.lastElementChild.innerHTML=gone.map(p=>`<div class="art-tile"><img loading="lazy" alt="" src="${file(p,shape(p),"-small")}"><span>${esc(say(p.title))}</span><button type="button" class="soft" data-back="${esc(p.id)}" aria-label="${tr`Put back: ${esc(say(p.title))}`}">${tr`Put back`}</button></div>`).join("");
  };
  const drop=b=>{
    const id=b.dataset.drop;
    if(left().length<2)return tell(tr`This is the last one, so it cannot be deleted.`);
    // The keyboard goes on with the picture beside it.
    const row=[...root.querySelectorAll("[data-drop]")].filter(x=>!x.parentElement.hidden),at=row.indexOf(b);
    save({gone:{[id]:true}});
    sync();draw();
    (row[at+1]||row[at-1])?.focus({preventScroll:true});
    tell(`<span>${tr`Deleted “${esc(say(find(id).title))}”`}</span><button type="button" class="soft" data-back="${esc(id)}">${tr`Undo`}</button>`);
  };
  const restore=id=>{
    save({gone:{[id]:null}});
    if(note.querySelector("button")?.dataset.back===id)note.replaceChildren();
    sync();draw();
  };
  const sync=root.sync=()=>{
    const now=shownNow();
    sort();
    for(const b of root.querySelectorAll("[data-scope]"))b.setAttribute("aria-pressed",b.dataset.scope===scope);
    root.querySelector(".art-over").hidden=scope!=="all";
    root.querySelector("[data-act=follow]").hidden=!own(at);
    daily.checked=look.daily;
    if(motion)motion.checked=look.motion;
    if(films)films.checked=wantsFilms();
    for(const slider of sliders)slider.value=look[slider.dataset.part];
    count();
    for(const b of root.querySelectorAll("[data-id]"))b.setAttribute("aria-pressed",b.dataset.id===now);
  };
  const shownNow=()=>scope==="space"?choice(s):current(s,at);
  const held=(where,pick)=>Object.fromEntries(where.map(w=>[w,{id:pick(w),day:today()}]));
  const use=id=>{
    // A picture for the workspace shows here as well. Other conversations keep their own, unless it is meant for everywhere.
    if(scope==="here")save({rooms:{[at]:id}});
    else{
      const free=scope==="all"?Object.keys(look.rooms):look.rooms[at]?[at]:[];
      save({picks:held(scope==="all"?spaces:[s],()=>id),...free.length&&{rooms:Object.fromEntries(free.map(key=>[key,null]))}});
    }
    sync();draw();
  };
  daily.onchange=()=>{
    // Switching the daily change off keeps what is on screen.
    save({daily:daily.checked,...!daily.checked&&{picks:held(spaces,choice)}});
    sync();draw();
  };
  if(motion)motion.onchange=()=>{save({motion:motion.checked});draw();};
  if(films)films.onchange=()=>askFilms(films.checked);
  const reset=part=>{save({[part]:usual[part]});light();sync();};
  for(const slider of sliders){
    const part=slider.dataset.part;
    slider.oninput=()=>{look[part]=Number(slider.value);light();count();};
    slider.ondblclick=()=>reset(part);
    slider.onchange=()=>save({[part]:Number(slider.value)});
  }
  const picker=root.querySelector("[type=file]");
  if(picker)picker.onchange=async()=>{
    const chosen=[...picker.files],picked=chosen.slice(0,ONCE),button=picker.previousElementSibling,lost=[];
    // One more picture in the list would change what the daily change picks for today, so today keeps what it has.
    const kept=look.daily&&held(spaces,choice);
    picker.value="";button.disabled=true;
    let done=0;
    for(const [n,one] of picked.entries()){
      tell(esc(tr`Uploading ${n+1} of ${picked.length}: ${one.name}`),0);
      try{
        const p=await upload(one);
        // Another tab may have told of it already.
        for(const list of new Set([index.pictures,all]))if(!list.some(q=>q.id===p.id))list.push(p);
        const grid=picker.parentElement.nextElementSibling;
        grid.insertAdjacentHTML("afterbegin",tile(p));
        frame(grid.querySelector("[data-id]"));
        if(kept&&!done)save({picks:kept});
        binned=null;sync();done++;
      }catch(error){lost.push(tr`“${one.name}” was not added: ${error.message}`);}
    }
    button.disabled=false;
    if(chosen.length>ONCE)lost.push(tr`At most 10 at once. The others were not uploaded.`);
    tell(esc([done?tr`${done} added, first under “Landscapes”.`:"",...lost].filter(Boolean).join(" ")),lost.length?20000:9000);
  };
  root.onclick=e=>{
    const b=e.target.closest("button");
    if(!b)return;
    if(b.dataset.id)use(b.dataset.id);
    else if(b.dataset.save)download(find(b.dataset.save));
    else if(b.dataset.act==="add")picker.click();
    else if(b.dataset.scope){scope=b.dataset.scope;sync();}
    else if(b.dataset.act==="follow"){save({rooms:{[at]:null}});sync();draw();}
    // The next tile moves under the finger, so the second half of a double tap does not count.
    else if(b.dataset.drop){if(e.detail<2)drop(b);}
    else if(b.dataset.back)restore(b.dataset.back);
    else if(b.dataset.open)enlarge(b.dataset.open,use);
    else if(b.dataset.act==="usual")reset("open");
    else if(b.dataset.act==="open")enlarge(shownNow(),use);
    else if(b.dataset.act==="other"){
      const rest=left().filter(p=>p.id!==shownNow());
      if(rest.length)use(rest[Math.floor(Math.random()*rest.length)].id);
    }
  };
  sync();
  return section=root;
}
