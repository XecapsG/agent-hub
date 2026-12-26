// Plays the drawn movements of one character: sheets of 256 x 256 frames in rows of eight, listed in img/pet/pet.json.
// The list says which movements exist. For a missing one the caller shows its still picture.
import {onFilms,quiet,sparing} from "./phone.js";
const FRAME=256,KEEP=["idle","wave","carried"],MORE=3,LATE=1500,BEGUN=6;
const calm=matchMedia("(prefers-reduced-motion:reduce)");
let list=null;
// The server may only be busy. Then the next character asks again.
const listed=()=>list||=fetch("/img/pet/pet.json").then(reply=>reply.ok?reply.json():Promise.reject()).catch(()=>{list=null;return {};});

// watched() tells whether anybody can see her. shown(on) says whether the film or the still is to be seen.
export function film(canvas,{watched,shown}){
  const pen=canvas.getContext("2d"),failed=new Set();
  let index=null,who="",clips={},want="idle",turn="",soon=0,held=false,now="",way=0,frame=0,timer=0,job=0,spared=false;
  const entry=state=>index?.characters?.[who]?.[state];
  const ready=state=>!!clips[state]?.picture;

  function draw(){
    const {picture,cell,across}=clips[now],side=canvas.width;
    pen.imageSmoothingQuality="high";
    pen.clearRect(0,0,side,side);
    pen.drawImage(picture,frame%across*cell,Math.floor(frame/across)*cell,cell,cell,0,0,side,side);
  }
  // Which movement belongs here now. Empty means the still picture.
  function due(){
    if(calm.matches)return "";
    if(held)return ready("carried")?"carried":"";
    if(turn&&(index&&!entry(turn)||soon&&performance.now()>soon))turn="",soon=0;
    if(turn)return ready(turn)?turn:now;
    if(!entry(want))return "";
    if(!ready(want))return failed.has(entry(want).file)?"":now;
    // A movement without a loop has had its turn.
    return entry(want).loop?want:ready("idle")?"idle":"";
  }
  // A sheet shows her walking to one side. The other way is its mirror image.
  const turned=()=>canvas.classList.toggle("mirrored",now==="walk"&&!!way&&way!==(entry(now).faces==="left"?-1:1));
  // Movements begin and end with the first frame of idle, so a change waits for it. A hand is faster, and so is a stop.
  function sync(){
    const next=due();
    if(next===now)return;
    if(next&&next===turn&&soon)soon=0;
    else if(next&&now&&frame&&next!=="carried"&&now!=="carried"&&now!=="walk")return;
    now=next;frame=0;
    if(now)draw();
    turned();
    shown(!!now);
    beat();
  }
  function beat(){
    clearTimeout(timer);
    timer=now&&!document.hidden?setTimeout(tick,watched()?1000/(index.fps||12):500):0;
  }
  function tick(){
    if(calm.matches)return sync();
    if(watched()&&!document.hidden){
      if(++frame>=entry(now).frames){
        frame=0;
        if(now===turn)turn="";
        sync();
      }
      if(now)draw();
    }
    beat();
  }
  function drop(state){
    clips[state]?.picture?.close();
    delete clips[state];
  }
  async function bring(state){
    const data=entry(state),own=job;
    if(!data||clips[state]||failed.has(data.file))return;
    // Three movements stay in memory, and the last few of the others.
    const others=Object.keys(clips).filter(other=>!KEEP.includes(other)&&other!==now&&other!==turn);
    if(!KEEP.includes(state))others.slice(0,Math.max(0,others.length-MORE+1)).forEach(drop);
    const clip=clips[state]={};
    try{
      const reply=await fetch(`/img/pet/${data.file}?v=${data.v||0}`);
      if(!reply.ok)throw new Error();
      const whole=await createImageBitmap(await reply.blob());
      // Small screens need no more than she is drawn with. This also saves most of the memory.
      const across=Math.max(1,Math.round(whole.width/FRAME)),down=Math.max(1,Math.round(whole.height/FRAME)),cell=Math.min(FRAME,Math.ceil(130*devicePixelRatio));
      let picture;
      try{picture=await createImageBitmap(whole,{resizeWidth:across*cell,resizeHeight:down*cell,resizeQuality:"high"});}
      finally{whole.close();}
      if(own!==job||clips[state]!==clip)return picture.close();
      Object.assign(clip,{across,cell,picture});
    }catch{
      if(own!==job||clips[state]!==clip)return;
      // The server may only be busy, so ask once more. Until then the still stands in.
      delete clips[state];
      failed.add(data.file);
      setTimeout(()=>{failed.delete(data.file);if(entry(state)?.file===data.file)bring(state);},20000);
      if(turn===state)turn="";
    }
    sync();
  }
  document.addEventListener("visibilitychange",()=>{if(document.hidden){clearTimeout(timer);timer=0;}else if(now)beat();});

  const player={
    // The character in use. The sheets of the one before are given back.
    async use(name){
      if(name===who)return;
      const own=++job;
      Object.keys(clips).forEach(drop);
      who=name;now="";frame=0;index=null;spared=null;
      shown(false);beat();
      await quiet;
      // Nothing listed means that the still stays.
      if(own!==job)return;
      const known=(spared=calm.matches||sparing())?{}:await listed();
      if(own!==job)return;
      index=known;
      // The others follow when they are needed.
      for(const state of new Set(["idle",turn||want]))if(own===job)await bring(state);
      if(own===job)sync();
    },
    show(state){
      if(state===want)return;
      want=state;
      if(state==="wave"||entry(state)&&!entry(state).loop)turn=state,soon=0;
      bring(state);sync();
    },
    // Her hanging in a hand is fetched as soon as a hand comes near, and so are her likely answers.
    async near(more=[]){for(const state of ["carried",...more])await bring(state);},
    // An answer to a touch: the first of these movements that exists, once and at once. One that has just begun goes on,
    // unless this one must be seen. One that arrives too late is left out.
    answer(states,must){
      const state=!calm.matches&&states.find(name=>entry(name)&&!failed.has(entry(name).file));
      if(!state)return "";
      if(turn&&turn===now&&(turn===state||!must&&frame<BEGUN))return turn;
      turn=state;soon=performance.now()+LATE;
      bring(state);sync();
      return state;
    },
    hold(on){held=on;if(on)bring("carried");sync();},
    face(side){way=side;turned();},
    playing:()=>now,
    // The point of her collar in a frame, as shares of its size.
    grab(){const at=ready("carried")&&!calm.matches&&entry("carried").grab;return at?at.map(n=>n/FRAME):null;},
    size(css){
      const side=Math.min(FRAME,Math.round(css*devicePixelRatio));
      if(canvas.width===side)return;
      canvas.width=canvas.height=side;
      if(now)draw();
    },
    knows:state=>!calm.matches&&!!entry(state)&&!failed.has(entry(state).file),
    listed:async state=>Object.values((await listed()).characters||{}).some(own=>own[state])};
  function reconsider(){
    const name=who;
    if(!name||spared===null||(calm.matches||sparing())===spared)return;
    who="";
    return player.use(name);
  }
  calm.addEventListener("change",reconsider);
  onFilms(reconsider);
  return player;
}
