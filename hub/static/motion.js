// The moving version of a background picture. It lies exactly over the still, with the same strength behind text.
// It plays only while somebody can see it. Until it plays, and whenever it cannot, the still stays.
import {onFilms,quiet,sparing} from "./phone.js";
import {films,live} from "./scenes.js";

const calm=matchMedia("(prefers-reduced-motion: reduce)"),broken=new Set();
const wall=document.querySelector("#wall");
let wanted=null,name="",player=null,layer=null,behind=0,seen=[0,0],may=false,asleep=0;

// The settings dialog lies beside the picture. Every other dialog covers it, and some show a video themselves.
const visible=()=>!document.hidden&&!document.querySelector("dialog[open]:not(#sheet)");
export const allowed=()=>!calm.matches;

function stop(){
  if(!layer)return;
  wall.classList.remove("art-moving");
  layer.remove();layer=null;
  player.stop();player=null;
}
function start(){
  const own=layer=document.createElement("div");
  own.className="art-layer";
  behind=0;seen=[0,0];
  own.setAttribute("aria-hidden","true");
  wall.prepend(own);
  player=(wanted.file.endsWith(".js")?live:films)(own,wanted,{
    shown(){if(layer===own)wall.classList.add("art-moving");},
    failed(){if(layer===own)fail();},
  });
}
function fail(){broken.add(name);stop();}
function sync(){
  if(!may)return;
  if(!wanted||!allowed()||broken.has(name)||sparing())return stop();
  clearTimeout(asleep);
  // A look at another tab only pauses it. After a minute out of sight the live canvas gives its memory back; a film stays, or it would be loaded again.
  if(document.hidden&&layer&&wanted.file.endsWith(".js"))asleep=setTimeout(()=>{if(document.hidden)stop();},60000);
  if(!visible())return player?.pause();
  if(!layer)start();
  player.play();
}
// Nothing means the still alone. The files of a scene come together and carry marks of their content in their names, so after a
// change of one the whole scene begins anew, and old and new never mix.
export function moving(scene){
  const next=JSON.stringify(scene);
  if(next!==name){stop();wanted=scene;name=next;}
  sync();
}
// Without a graphics card a loop costs more than one processor core and slows down typing. Half a minute of that is enough.
setInterval(()=>{
  const now=player?.frames();
  if(!now)return;
  const late=now[0]-seen[0]>(now[1]-seen[1])*.2;
  seen=now;
  behind=late?behind+1:0;
  if(behind===3)fail();
},10000);
quiet.then(()=>{may=true;sync();});
onFilms(sync);
document.addEventListener("visibilitychange",sync);
calm.addEventListener("change",sync);
const dialogs=new MutationObserver(sync);
dialogs.observe(document.documentElement,{subtree:true,attributeFilter:["open"]});
dialogs.observe(document.body,{childList:true});
