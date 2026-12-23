// Moving backgrounds with people in them. motion.js decides when one may play and what happens when it fails.

// A scene of films: a quiet one that repeats and, now and then, one of its acts. Each file begins and ends on the same frame,
// so the next one takes over there unseen. Without acts it is a plain loop.
const LEAD=3;  // Seconds before the end at which the next file starts loading. Only then are there two.
// Somebody who moves all the time is as unreal as somebody who never does: seconds of quiet, the least and the spread.
const FIRST=[10,26],BETWEEN=[20,28];

export function films(box,scene,{shown,failed}){
  let now=null,next=null,going=false,asked=false,at=0,clock=0,last="",rest=some(FIRST);
  const done=[0,0],ended={};

  function some([least,spread]){return least+Math.random()*spread;}
  function open(act){
    const video=document.createElement("video"),part={video,act,ready:false};
    Object.assign(video,{muted:true,loop:!act,playsInline:true,disablePictureInPicture:true,disableRemotePlayback:true,preload:"auto",tabIndex:-1});
    video.onerror=()=>{if(part===now||part===next)failed();};
    video.onplaying=()=>{if(part===now)shown();};
    video.ontimeupdate=()=>{if(part===now)look();};
    video.onended=()=>{if(part===now)change();};
    video.oncanplaythrough=()=>{
      if(part!==next)return;
      // Its first frame lies ready below the running film.
      part.ready=true;now.video.loop=false;
      if(now.video.ended)change();
    };
    box.prepend(video);
    video.src=act?act.file:scene.file;
    return part;
  }
  function close({video}){
    const q=video.getVideoPlaybackQuality();
    done[0]+=q.droppedVideoFrames;done[1]+=q.totalVideoFrames;
    video.remove();
    // Without this a browser may go on loading, and it would keep the decoder.
    video.pause();video.removeAttribute("src");video.load();
  }
  function forget(){
    if(next)close(next);
    next=null;asked=false;
    if(!now.act)now.video.loop=true;
  }
  function look(){
    if(!going)return;
    const {currentTime:t,duration}=now.video;
    // The quiet film began again. What was not loaded by then has to wait for another time.
    if(t<at){clock+=duration;forget();}
    at=t;
    if(asked||next||duration-t>LEAD)return;
    asked=true;
    const act=now.act?null:choose(clock+duration);
    if(now.act||act)next=open(act);
  }
  function choose(then){
    if(then<rest)return null;
    const free=(scene.acts||[]).filter(a=>a.name!==last&&!a.not_after.includes(last)&&then-(ended[a.name]??-Infinity)>=a.pause);
    return free[Math.floor(Math.random()*free.length)]||null;
  }
  function change(){
    // An act that ends before the quiet film is there stays on its last frame, which looks like the still.
    if(!going||!next?.ready)return;
    const old=now;
    clock+=old.video.duration;
    if(old.act){last=old.act.name;ended[last]=clock;rest=clock+some(BETWEEN);}
    now=next;next=null;asked=false;at=0;
    play();
    close(old);
  }
  function play(){
    going=true;
    const {video}=now;
    // Playing a film that has ended would show it again.
    if(video.ended){if(!next)next=open(null);return;}
    video.play().catch(error=>{
      // The browser does not let it play, for example to save power.
      if(error.name==="NotAllowedError"&&video===now?.video)failed();
    });
  }
  now=open(null);
  return {
    play,
    pause(){going=false;forget();now.video.pause();},
    stop(){
      const all=[now,next];
      now=next=null;
      for(const part of all)if(part)close(part);
    },
    // Late frames and all frames so far, or nothing while it does not play.
    frames(){
      if(now.video.paused)return null;
      const q=now.video.getVideoPlaybackQuality();
      return [done[0]+q.droppedVideoFrames,done[1]+q.totalVideoFrames];
    },
  };
}

// A scene that is drawn live, a figure in layers before real 3D crystals. Its program brings three.js, so it loads only here.
// She looks after the pointer anywhere in the window. A click counts where there is neither text nor a control.
const BARE="main,#thread,#view,.stream,#flow,.conversation,.dialogue,.chat-turn,.welcome,.workspace",SHARP=8.3e6,FPS=30,SLOW=20;

export function live(box,scene,{shown,failed}){
  const canvas=document.createElement("canvas"),end=new AbortController();
  let actor=null,going=false,place=null,timer=0,looks=0,slow=0;
  const listen=(kind,fn)=>addEventListener(kind,fn,{passive:true,signal:end.signal});
  const fail=()=>{if(!end.signal.aborted)failed();};
  // As large as the still, also where that reaches over the edge of the window.
  function size(){
    place=canvas.getBoundingClientRect();
    return [place.width,place.height,Math.min(devicePixelRatio,1.5,Math.sqrt(SHARP/place.width/place.height))];
  }
  box.append(canvas);
  (async()=>{
    const {start}=await import(scene.file);
    if(end.signal.aborted)return;
    const [width,height,ratio]=size(),own=await start(canvas,{width,height,ratio,fps:FPS,onlost:fail});
    // Something else was chosen in the meantime.
    if(end.signal.aborted)return own.stop();
    actor=own;
    if(!going)actor.pause();
    shown();
  })().catch(fail);
  listen("pointermove",e=>{if(going)actor?.pointer(e.clientX-place.left,e.clientY-place.top);});
  listen("click",e=>{if(going&&e.target.matches?.(BARE)&&getSelection().isCollapsed)actor?.touch(e.clientX-place.left,e.clientY-place.top);});
  listen("resize",()=>{clearTimeout(timer);timer=setTimeout(()=>{if(!end.signal.aborted)actor?.resize(...size());},200);});
  return {
    play(){going=true;actor?.resume();},
    pause(){going=false;actor?.pause();},
    stop(){end.abort();actor?.stop();actor=null;},
    // The program draws a smaller picture by itself when it is late. This is for a machine that cannot do even that.
    frames(){
      if(!going||!actor)return null;
      if(actor.stats().fps<SLOW)slow++;
      return [slow,++looks];
    },
  };
}
