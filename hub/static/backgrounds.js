// Workspace background pictures.
import {say,tr} from "./lang.js";
import {esc,fold} from "./ui.js";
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
let spaces=[],space="",place="",ready=false,drawn="",shown=null,strong=1,turn=0,opened=async()=>{},width=innerWidth,tall=upright(),touched=Date.now(),section=null;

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
  if(blob?.type!=="image/webp")throw new Error(tr`Browser cannot create WebP. Image not added. Use a browser with WebP support.`);
  return text(new Uint8Array(await blob.arrayBuffer()));
}
async function upload(picked){
  if(picked.size>MOST)throw new Error(tr`Image over 40 MB. Not added. Choose a smaller image.`);
  const source=await createImageBitmap(picked).catch(()=>null);
  if(!source)throw new Error(tr`Image unreadable. Not added. Choose another image.`);
  try{
    if(Math.max(source.width,source.height)<LEAST)throw new Error(tr`Image too small. Not added. Choose one at least 800 pixels on the long side.`);
    const spots=painted(source,60,60).getContext("2d").getImageData(0,0,60,60).data.filter((_,n)=>n%4<3);
    const body={title:picked.name.replace(/\.[^.]*$/,""),large:await webp(source,2560),small:await webp(source,480),raw:text(spots)};
    const res=await fetch("/controller/wallpaper",{method:"POST",headers:{"Content-Type":"application/json","X-Hub":"1"},body:JSON.stringify(body)}).catch(()=>null);
    const answer=await res?.json().catch(()=>null);
    if(!res?.ok||!answer?.picture)throw new Error(say(answer?.error,tr`Upload unconfirmed. Check the picture list.`));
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
// To read a picture stops a phone for a third of a second, and the same one in a window of the same size always gives the same answer.
// So the browser keeps the last answers. READING changes with the way they are worked out, here or in glass.js.
const GROUNDS=page.dataset.hub+"-grounds",READING=1,ANSWERS=24;
let grounds=null;
function answers(){
  if(!grounds)try{grounds=new Map(JSON.parse(localStorage.getItem(GROUNDS)));}catch{grounds=new Map();}
  return grounds;
}
// A picture that this browser has measured before is on its disk.
const known=id=>[...answers().keys()].some(key=>key.startsWith(JSON.stringify([READING,id]).slice(0,-1)+","));
function ground(asked,read){
  const key=JSON.stringify([READING,...asked]);
  if(!answers().has(key)){
    grounds.set(key,read());
    while(grounds.size>ANSWERS)grounds.delete(grounds.keys().next().value);
    try{localStorage.setItem(GROUNDS,JSON.stringify([...grounds]));}catch{/* Private window: it reads again next time. */}
  }
  return grounds.get(key);
}
// The panes are equally thin over every picture. Words and surfaces bring their own ground, as dark as the brightest place they can
// stand on needs, also at full brightness. The limit is the brightest ground for grey notes and links. All surfaces share one ground.
function measure(){
  const p=find(drawn.split("/")[0]);
  if(!p||!shown)return;
  const own=p[shape(p)],film=loop(p,shape(p))?Math.min(1,own.video.dim/own.dim):1,style=getComputedStyle(page),at=getComputedStyle(wall,"::before");
  const reach=parseFloat(style.getPropertyValue("--reach")),below=parseFloat(style.getPropertyValue("--bar"));
  const tint=[1,3,5].map(n=>parseInt((p.palette?.surface||"#12122c").slice(n,n+2),16)*.9);
  const {backgroundSize:size,backgroundPosition:spot}=at,to=tall?innerWidth:reach;
  const parts=ground([drawn,innerWidth,innerHeight,size,spot,to,below,tint,!!p.own],()=>{
    const {share,strong}=through(shown,...size.split(" ").map(parseFloat),...spot.split(" ").map(parseFloat),p.own);
    return {strong,box:share({limit:.055,tint}),chat:share({to,below,limit:.09,tint}),page:share({below,limit:.08,tint})};
  });
  strong=parts.strong;
  for(const name of ["box","chat","page"]){
    const need=(parts[name]*film).toFixed(3);
    if(page.style.getPropertyValue("--need-"+name)!==need)page.style.setProperty("--need-"+name,need);
  }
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
    // A picture is larger than all words of a page. Unless it is on the disk, it comes after the page that was opened.
    if(!known(next)){await opened();if(n!==turn)return;}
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
export function startBackgrounds(list,view){
  spaces=list;opened=view||opened;
  lines();
  onSun(light);
  onLook(()=>{draw();if(section?.isConnected)section.sync();});
  // What this browser remembers is drawn at once. The server's answer may still change it.
  startLook().finally(()=>{ready=true;draw();});
  for(const kind of ["pointerdown","pointermove","wheel","keydown","touchmove"])addEventListener(kind,()=>{touched=Date.now();},{passive:true});
  // An on-screen keyboard changes the height only, so only a new width counts as turning the screen.
  addEventListener("resize",()=>{if(innerWidth!==width){width=innerWidth;if(tall!==upright()){tall=!tall;draw();}}clearTimeout(timer);
    // While a phone shows its keyboard the picture is only cut off, and whoever taps the field wants to write at once.
    timer=setTimeout(()=>{if(!page.classList.contains("typing"))measure();},300);});
  // The daily picture changes while nobody looks: on a hidden page, or after an hour without input.
  document.addEventListener("visibilitychange",()=>{if(document.hidden&&look.daily)draw();});
  setInterval(()=>{if(look.daily&&Date.now()-touched>HOUR)draw();},10*60000);
}

// One picture at a time: use it, save it, take it out of the list.
function enlarge(id,use,drop){
  const box=document.createElement("dialog"),all=left();
  if(!all.length)return;
  let at=all.findIndex(p=>p.id===id);
  box.className="art-viewer";
  box.innerHTML=`<img alt=""><div class="row"><button type="button" data-step="-1">${tr`← Previous`}</button><strong></strong>
    <button type="button" class="soft" data-use>${tr`Use this one`}</button><button type="button" data-save>${tr`Download`}</button><button type="button" data-drop>${tr`Delete`}</button><button type="button" data-step="1">${tr`Next →`}</button><button type="button" data-shut>${tr`Close`}</button></div>`;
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
    else if(b&&"drop" in b.dataset){drop(all[at].id);box.close();}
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

// What is on the wall, in one line for the first screen of the settings.
export function pictureLine(s){
  const p=find(current(s,place));
  return [p?tr`Background: ${say(p.title)}`:tr`No background`,look.daily&&tr`New wallpaper every day`].filter(Boolean).join(" · ");
}
// Settings > Appearance > Background. The gallery and the fine settings are built when they are opened.
export function backgroundPanel(s,name){
  const root=document.createElement("section"),all=index.pictures,at=place;
  // Where a tap puts the picture: here, in the workspace, or everywhere.
  let scope=at&&(own(at)||at!=="chat/"+s)?"here":"space";
  root.id="backgrounds";
  root.className=tall?"":"art-wide";
  if(!all.length){
    root.innerHTML=`<p>${tr`Image list unavailable. Display unchanged. Reload the page.`}</p>`;
    return root;
  }
  root.innerHTML=`<div class="art-scope"><span>${tr`Apply to`}</span><div class="look-tabs" role="group" aria-label="${tr`Apply to`}">${at?`<button type="button" data-scope="here">${tr`This chat`}</button>`:""}<button type="button" data-scope="space">${tr`All of ${esc(name)}`}</button><button type="button" data-scope="all">${tr`Everywhere`}</button></div></div>
    <small class="art-over" hidden>${tr`A new picture replaces the ones chosen for single workspaces and chats. You can’t undo this.`}</small>
    <div class="row art-actions"><button type="button" class="soft" data-act="other">${tr`Another wallpaper`}</button><button type="button" class="soft" data-act="open">${tr`See full size`}</button><button type="button" class="soft" data-act="follow">${tr`Same as the project`}</button></div>`;
  const note=document.createElement("p");
  note.className="art-note";
  note.setAttribute("role","status");
  root.append(fold(tr`Choose a picture`,gallery),fold(tr`More`,details),note);
  const tell=(html,stays=9000)=>{
    clearTimeout(noted);
    note.innerHTML=html;
    if(stays)noted=setTimeout(()=>note.replaceChildren(),stays);
  };
  const shownNow=()=>scope==="space"?choice(s):current(s,at);
  let paint=()=>{},count=()=>{};  // The gallery and the details, once they are there.
  const sync=root.sync=()=>{
    for(const b of root.querySelectorAll("[data-scope]"))b.setAttribute("aria-pressed",b.dataset.scope===scope);
    root.querySelector(".art-over").hidden=scope!=="all";
    root.querySelector("[data-act=follow]").hidden=!own(at);
    paint();count();
  };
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
  const drop=id=>{
    if(left().length<2)return tell(tr`Last wallpaper kept. Add another wallpaper before deleting this one.`);
    save({gone:{[id]:true}});
    sync();draw();
    tell(`<span>${tr`Deleted “${esc(say(find(id).title))}”`}</span><button type="button" class="soft" data-back="${esc(id)}">${tr`Undo`}</button>`);
  };
  const restore=id=>{
    save({gone:{[id]:null}});
    if(note.querySelector("button")?.dataset.back===id)note.replaceChildren();
    sync();draw();
  };
  // One group at a time, first the one of the picture on the wall. Own pictures stand first, the newest before the others.
  function gallery(){
    const box=document.createElement("div"),sorted=list=>[...list.filter(p=>p.own).reverse(),...list.filter(p=>!p.own)];
    let shown=group(find(shownNow())||all[0]),drawn="";
    box.className="art-all";
    box.innerHTML=`<div class="look-tabs" role="group" aria-label="${tr`Choose a picture`}"></div><div class="art-grid"></div>${index.add?`<button type="button" class="soft art-add" data-act="add">${tr`Upload`}</button><input type="file" accept="image/png,image/jpeg,image/webp,image/avif" multiple hidden>`:""}
      <details class="art-gone"><summary></summary><div class="art-grid"></div></details>`;
    const [tabs,grid]=box.children,bin=box.querySelector(".art-gone"),picker=box.querySelector("[type=file]");
    const tile=p=>`<div class="art-tile"><button type="button" data-id="${esc(p.id)}" title="${tr`Use this one`}"><img loading="lazy" alt="" src="${file(p,shape(p),"-small")}"><span>${esc(say(p.title))}${word(p)}</span></button>
      <button type="button" class="art-open" data-open="${esc(p.id)}" aria-label="${tr`See full size: ${esc(say(p.title))}`}" title="${tr`See full size`}"><svg class="i" viewBox="0 0 24 24"><path d="M4.5 9.5v-3a2 2 0 0 1 2-2h3m5 0h3a2 2 0 0 1 2 2v3m0 5v3a2 2 0 0 1-2 2h-3m-5 0h-3a2 2 0 0 1-2-2v-3"/></svg></button></div>`;
    paint=()=>{
      const here=left(),some=groups.filter(g=>here.some(p=>group(p)===g)),gone=all.filter(p=>look.gone[p.id]);
      // A group can lose its last picture and get it back. The tab the owner chose waits for it.
      const tab=some.includes(shown)?shown:some[0];
      const rows=sorted(here.filter(p=>group(p)===tab)),key=[tab,some,rows.map(p=>p.id),gone.map(p=>p.id)].join("/");
      if(key!==drawn){
        drawn=key;
        tabs.innerHTML=some.map(g=>`<button type="button" data-group="${g}" aria-pressed="${g===tab}">${g}</button>`).join("");
        grid.innerHTML=rows.map(tile).join("");
        for(const b of grid.querySelectorAll("[data-id]")){
          const p=find(b.dataset.id),{x,y,ratio}=p[shape(p)],part=tall?3/5:3/2;
          b.firstElementChild.style.objectPosition=aim(ratio,part,x)+" "+aim(1/ratio,1/part,y);
        }
        bin.hidden=!gone.length;
        bin.firstElementChild.textContent=tr`${gone.length} deleted`;
        bin.lastElementChild.innerHTML=gone.map(p=>`<div class="art-tile"><img loading="lazy" alt="" src="${file(p,shape(p),"-small")}"><span>${esc(say(p.title))}</span><button type="button" class="soft" data-back="${esc(p.id)}" aria-label="${tr`Restore picture: ${esc(say(p.title))}`}">${tr`Restore picture`}</button></div>`).join("");
      }
      const now=shownNow();
      for(const b of grid.querySelectorAll("[data-id]"))b.setAttribute("aria-pressed",b.dataset.id===now);
    };
    tabs.onclick=e=>{if(e.target.dataset.group){shown=e.target.dataset.group;paint();}};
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
          if(kept&&!done)save({picks:kept});
          shown=group(p);paint();done++;
        }catch(error){lost.push(error.name==="Error"&&error.message||tr`Some images were not added. Check the image list.`);}
      }
      button.disabled=false;
      if(chosen.length>ONCE)lost.push(tr`Limit of 10 at once. Extra images not uploaded. Upload in batches.`);
      tell(esc([done?tr`${done} added, first under “Landscapes”.`:"",...lost].filter(Boolean).join(" ")),lost.length?20000:9000);
    };
    paint();
    return box;
  }
  function details(){
    const box=document.createElement("div"),lively=all.some(p=>p.p?.video||p.l?.video);
    box.className="art-more";
    box.innerHTML=`<label class="art-daily"><input type="checkbox">${tr`New wallpaper every day`}<small>${tr`No changes during use. Your pick stays until tomorrow. Chat backgrounds stay indefinitely.`}</small></label>
    ${lively?`<label class="art-motion"><input type="checkbox">${tr`Animated wallpaper`}<small>${allowed()?tr`Pictures with an animated version move slowly, and stop when you leave the page.`:tr`This device asks for less motion, so only still pictures are shown.`}</small></label>${small()?`<label class="art-films"><input type="checkbox" data-films>${tr`Also on mobile data and slow networks`}<small>${tr`Each film uses 5 to 15 MB. Turn off for still images and characters on these networks.`}</small></label>`:""}`:""}
    <label class="art-light"><span>${tr`Brightness`}</span><input type="range" min="0" max="100" step="5" data-part="shine" aria-label="${tr`Wallpaper brightness`}"></label>
    <label class="art-light"><span>${tr`Transparency`}</span><input type="range" min="0" max="100" data-part="open" aria-label="${tr`Interface transparency`}"><output></output><button type="button" class="soft" data-act="usual">${tr`Reset`}</button>
      <small>${tr`0 is solid, 100 leaves only the wallpaper. The default is ${usual.open}. Beyond that, text gets harder to read.`}</small></label>`;
    const daily=box.querySelector(".art-daily input"),motion=box.querySelector(".art-motion input"),films=box.querySelector("[data-films]"),sliders=box.querySelectorAll("[type=range]");
    const number=box.querySelector("output"),back=box.querySelector("[data-act=usual]");
    const amount=()=>{number.value=look.open;back.style.visibility=look.open===usual.open?"hidden":"";};
    count=()=>{
      daily.checked=look.daily;
      if(motion)motion.checked=look.motion;
      if(films)films.checked=wantsFilms();
      for(const slider of sliders)slider.value=look[slider.dataset.part];
      amount();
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
      slider.oninput=()=>{look[part]=Number(slider.value);light();amount();};
      slider.ondblclick=()=>reset(part);
      slider.onchange=()=>save({[part]:Number(slider.value)});
    }
    back.onclick=()=>reset("open");
    count();
    return box;
  }
  root.onclick=e=>{
    const b=e.target.closest("button");
    if(!b)return;
    if(b.dataset.id)use(b.dataset.id);
    else if(b.dataset.act==="add")b.nextElementSibling.click();
    else if(b.dataset.scope){scope=b.dataset.scope;sync();}
    else if(b.dataset.act==="follow"){save({rooms:{[at]:null}});sync();draw();}
    else if(b.dataset.back)restore(b.dataset.back);
    else if(b.dataset.open)enlarge(b.dataset.open,use,drop);
    else if(b.dataset.act==="open")enlarge(shownNow(),use,drop);
    else if(b.dataset.act==="other"){
      const rest=left().filter(p=>p.id!==shownNow());
      if(rest.length)use(rest[Math.floor(Math.random()*rest.length)].id);
    }
  };
  sync();
  return section=root;
}
