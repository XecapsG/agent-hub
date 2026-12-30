// What a phone does to the page: its keyboard covers the lower half, the sun shines on it, and its network is slow or costs money.
// phone.css has the sizes for a finger.
const root=document.documentElement,seen=window.visualViewport,touch=matchMedia("(pointer:coarse)"),SUN=root.dataset.hub+"-sun";
// Less than KEYS is only the bar of the browser that comes and goes. Below LOW there is no room for a title above the words.
const KEYS=150,LOW=340;
let width=0,most=0;

// How high the part of the window is that can be seen.
export const high=()=>root.classList.contains("typing")?seen.height:innerHeight;

// An iPhone lays the keyboard over the page and tells only the visual viewport. Without this the field to write in lies behind it.
// Android makes the window itself lower, as ultra.html asks for, so there only the classes count.
function look(){
  if(seen.scale>1.05)return;  // Zoomed in by hand.
  if(innerWidth!==width){width=innerWidth;most=0;}
  most=Math.max(most,innerHeight,seen.height);
  const typing=touch.matches&&most-seen.height>KEYS;
  root.classList.toggle("tight",touch.matches&&seen.height<LOW);
  if(typing!==root.classList.contains("typing")||typing&&root.style.getPropertyValue("--full")!==seen.height+"px"){
    root.classList.toggle("typing",typing);
    if(typing)root.style.setProperty("--full",seen.height+"px");
    else root.style.removeProperty("--full");
    dispatchEvent(new Event("room"));
    if(typing)requestAnimationFrame(show);
  }
  // The browser had pushed the page up to show a field that is in sight by itself now.
  if(typing&&(seen.offsetTop||scrollY))scrollTo(0,0);
}
// The field with the buttons that belong to it, or at least the field.
function show(){
  const field=document.activeElement;
  if(!field?.matches("textarea,input"))return;
  const form=field.closest(".u-input")?.closest(".composer");
  if(form)form.scrollTop=form.scrollHeight;  // Files and options come before the draft.
  if(!field.closest(".workspace,dialog"))return;
  field.closest("[data-key]")?.querySelector(".dc-send")?.scrollIntoView({block:"nearest"});
  field.scrollIntoView({block:"nearest"});
}
if(seen){
  for(const kind of ["resize","scroll"])seen.addEventListener(kind,look);
  look();
}

// Bright light: the picture goes dark and everything gets solid, on this device only. The owner's sliders stay as they are.
const told=[];
export const sunny=()=>"sun" in root.dataset;
export const onSun=fn=>told.push(fn);
function shine(on){
  root.toggleAttribute("data-sun",on);
  for(const fn of told)fn();
}
export function sunSwitch(button){
  const paint=()=>button.setAttribute("aria-pressed",sunny());
  onSun(paint);
  button.onclick=()=>{
    shine(!sunny());
    try{localStorage.setItem(SUN,sunny()?"1":"");}catch{/* Private window: until the page is closed. */}
  };
  paint();
}
try{if(localStorage.getItem(SUN))root.dataset.sun="";}catch{/* As above. */}

// Films, of the wallpaper and of the helper, are megabytes. They wait until the chat is there and no file has come for a moment.
const CALM=1500,MOST=30000;
export const quiet=new Promise(done=>{
  const look=()=>{
    const now=performance.now(),last=Math.max(0,...performance.getEntriesByType("resource").filter(r=>r.initiatorType!=="fetch").map(r=>r.responseEnd));
    const there=root.dataset.ready&&(!document.querySelector("#view .conversation")||document.querySelector("#view .bubble"));
    if(there&&now-last>CALM||now>MOST)done();
    else setTimeout(look,500);
  };
  look();
});
// A phone in a mobile or slow network leaves them out, unless the owner asks for them on this device. An iPhone does not tell its
// network. Check response time there, and throughput only when enough bytes came over the network.
const link=navigator.connection,ASKED=root.dataset.hub+"-films",ENOUGH=20000,FAST=1000,NEAR=120,changed=[];
let slow,since=0,asked=false;
try{asked=!!localStorage.getItem(ASKED);}catch{/* Private window. */}
function measured(){
  const parts=[...performance.getEntriesByType("navigation"),...performance.getEntriesByType("resource")]
    .filter(r=>r.transferSize&&r.responseStart&&(r.startTime??0)>=since&&!/\/(films|controller)\//.test(r.name)).sort((a,b)=>a.responseStart-b.responseStart);
  if(!parts.length)return since?undefined:false;
  let bytes=0,busy=0,end=0;
  for(const r of parts){
    bytes+=r.encodedBodySize;
    busy+=Math.max(0,r.responseEnd-Math.max(end,r.responseStart));
    end=Math.max(end,r.responseEnd);
  }
  return bytes>=ENOUGH&&bytes<busy*FAST||Math.min(...parts.map(r=>r.responseStart-r.requestStart))>NEAR;
}
export const small=()=>touch.matches||!!link?.saveData;
const fast=()=>(link?.type==="wifi"||link?.type==="ethernet")&&(link.downlink==null||link.downlink>=5);
// Only right after `quiet`: measured once per network.
export const sparing=()=>!asked&&small()&&(!!link?.saveData||link?.type==="cellular"||/[23]g/.test(link?.effectiveType)||link?.downlink!=null&&link.downlink<5||!fast()&&(slow??=measured())===true);
export const wantsFilms=()=>asked;
export const onFilms=fn=>changed.push(fn);
const films=()=>{for(const fn of changed)fn();};
export function askFilms(on){
  asked=on;
  try{localStorage.setItem(ASKED,on?"1":"");}catch{/* As above. */}
  films();
}
link?.addEventListener?.("change",()=>{slow=undefined;since=performance.now();films();});
