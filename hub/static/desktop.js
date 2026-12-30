// App downloads in Settings and the Windows button for a new version.
import {language,tr} from "./lang.js";
import {age,api} from "./ui.js";

const HUB=document.documentElement.dataset.hub,SETUP=HUB.toUpperCase()+"-Setup.exe";
export const DESKTOP=new RegExp("\\b"+HUB+"(-desktop)?/","i").test(navigator.userAgent);
// Only the workbench window has this bridge, and only from 1.0.1 on: read the state, look now, install what is ready.
const desk=DESKTOP&&window[HUB+"Update"]||null;
const PLACE=HUB+"-restart"+(desk?"":"-small"),MINE=new RegExp("^"+HUB+"-(window|floating)$");
let now=null,draw=()=>{},restart=()=>{};

// The memory of this tab ends with the program. boot.js brings back what stands there: the name of the window, which its unsent words belong to,
// and the mini chat.
function putAside(){
  try{
    const items={...JSON.parse(localStorage.getItem(PLACE))?.items};
    for(const key of Object.keys(sessionStorage))if(MINE.test(key))items[key]=sessionStorage.getItem(key);
    localStorage.setItem(PLACE,JSON.stringify({at:Date.now(),hash:desk?location.hash:"",items}));
    return true;
  }catch{/* A failed save blocks the restart. */}
}

// settle(word) keeps everything a refresh would lose, or says why not. waits() is the reason alone, keep() stores the drafts.
// reload() is a refresh that keeps them, and nothingLost() tells whether nobody would miss anything after it.
export function startDesktop({settle,waits,keep,toast,nothingLost,reload}){
  if(!DESKTOP)return;
  const line=new BroadcastChannel(HUB+"-restart");
  // Tray Quit and keyboard reload can skip the update button. Let Electron ask before losing work.
  addEventListener("beforeunload",event=>{
    const kept=keep(),saved=putAside();
    if(!kept||!saved||waits?.(true)){event.preventDefault();event.returnValue="";}
  });
  // The language was changed in the other window. This one follows, unless something here would be lost.
  addEventListener("storage",e=>{if(e.key===HUB+"-language"&&e.newValue!==language&&nothingLost())reload();});
  if(!desk){
    // The small window ends together with the program. It has something against it, or puts its words aside.
    line.onmessage=({data})=>{
      if(data!=="leaving")return;
      const reason=waits();
      if(reason)line.postMessage({reason});
      else if(!keep()||!putAside())line.postMessage({reason:tr`Unsaved changes. Update paused. Save first.`});
    };
    return;
  }
  const others=()=>new Promise(done=>{
    let reason="";
    line.onmessage=({data})=>{reason=data?.reason||reason;};
    line.postMessage("leaving");
    setTimeout(()=>done(reason),500);
  });
  const button=document.createElement("button");
  button.id="update";button.type="button";button.hidden=true;
  button.innerHTML='<span class="up-long"></span><span class="up-short" aria-hidden="true"></span>';
  document.querySelector("#refresh").before(button);
  let timer=0,leaving=false,checking=false;
  const paint=()=>{
    const loading=now?.state==="loading",ready=now?.state==="ready";
    const text=leaving?tr`Restarting…`:loading?tr`Downloading the new version, ${now.percent}%`:ready?tr`Update to ${now.next}`:"";
    button.hidden=!text;button.disabled=!ready||leaving;button.title=ready&&!leaving?tr`Restart into ${now.next} and come back to this page`:text;
    button.setAttribute("aria-label",text);
    button.firstChild.textContent=text;button.lastChild.textContent=leaving?"…":loading?now.percent+"%":tr`Update`;
    draw();
  };
  async function tick(){
    clearTimeout(timer);
    now=await desk.read().catch(()=>null);
    paint();
    timer=setTimeout(tick,["loading","asking"].includes(now?.state)?1000:15000);
  }
  restart=button.onclick=async()=>{
    // Only one restart may wait for drafts and take the other window's reply.
    if(leaving||checking)return;
    checking=true;
    try{if(!await settle(tr`Update`))return;}
    finally{checking=false;}
    leaving=true;paint();
    const reason=await others();
    const went=!reason&&putAside()&&await desk.install().catch(()=>false);
    if(!went)toast(reason?tr`Mini chat: ${reason}`:tr`Update not installed. Current version kept. Wait for automatic retry on exit.`);
    // The program ends within a moment. If it is still here, the button works again.
    setTimeout(()=>{leaving=false;tick();},went?15000:0);
  };
  document.addEventListener("visibilitychange",()=>{if(!document.hidden)tick();});
  tick();
}

// The version of the program that shows this page. The Android app appends its brand (letters and digits only) and version.
const ANDROID=/Android/i.test(navigator.userAgent);
const running=()=>(DESKTOP?new RegExp("\\b"+HUB+"(?:-desktop)?/([\\d.]+)","i"):
  new RegExp("\\b"+(document.querySelector("#home span").textContent.replace(/[^a-z0-9]/gi,"")||HUB)+"Android/(\\d+\\.\\d+\\.\\d+)$","i")).exec(navigator.userAgent)?.[1];
const number=v=>v.split(".").reduce((n,part)=>n*10000+Number(part),0);
// What runs on this device, for the first screen of the settings.
export async function appLine(){
  const mine=running(),found=await api("client"),latest=ANDROID?found.android?.version:found.version;
  if(!mine)return tr`This is a browser`+(latest?" · "+(ANDROID?tr`Android app ${latest} is available`:tr`Windows program ${latest} is available`):"");
  return tr`Running ${mine}`+" · "+(latest&&number(latest)>number(mine)?tr`version ${latest} is available`:tr`up to date`);
}

// Browser downloads work on small screens too.
function androidRow(box,newest){
  const mine=running(),line=mine?tr`Running ${mine}`:"",file=HUB.toUpperCase()+".apk";
  box.className="android";
  box.innerHTML=`<h2>${tr`Android app`}</h2><div><span role="status"></span><a class="soft" href="/client/${file}" download="${file}" hidden></a></div>`;
  const state=box.querySelector("span"),link=box.querySelector("a");
  state.textContent=line||tr`Reading the version…`;
  newest.then(({android})=>{
    if(!android){state.textContent=line||tr`Installer unavailable. Nothing downloaded. Check later.`;return;}
    const {version,size}=android;
    if(mine&&number(version)<=number(mine))return;
    state.textContent=(line||tr`Version ${version}`)+" · "+Math.ceil(size/1024)+" KB";
    link.textContent=mine?tr`Download ${version}`:tr`Download`;
    link.hidden=false;
  }).catch(()=>{state.textContent=(line?line+" · ":"")+tr`Version unavailable. Status unknown. Reopen Settings later.`;});
  return [box];
}

export function desktopRow(){
  const box=document.createElement("section");
  box.id="desktopRow";
  const newest=api("client");
  if(ANDROID)return androidRow(box,newest);
  if(DESKTOP){
    const mine=running()??tr`unknown`;
    let latest="…",said="";
    box.innerHTML=`<h2>${tr`Windows app`}</h2><div><span></span><button type="button" class="soft" hidden></button></div><small role="status"></small>`;
    const [facts]=box.querySelectorAll("span"),button=box.querySelector("button"),words=box.querySelector("small");
    draw=()=>{
      const ready=now?.state==="ready",busy=now?.state==="asking";
      facts.textContent=(tr`Running ${mine}`+" · "+tr`latest ${now?.next||latest}${desk&&now?` · ${now.looked?tr`checked ${age(now.looked/1000)}`:tr`not checked yet`}`:""}`);
      button.hidden=!desk||!now;button.disabled=busy;button.textContent=ready?tr`Update to ${now.next}`:tr`Check for updates`;
      const text=!desk?tr`New versions download in the background and install when you quit: right-click the small icon at the lower right of the screen, choose “Quit”, then open the app again. Closing the window does not quit it.`
        :now&&(said||["loading","ready"].includes(now.state))?now.words:"";
      if(words.textContent!==text)words.textContent=text;
    };
    button.onclick=async()=>{
      if(now?.state==="ready")return restart();
      said=true;button.disabled=true;words.textContent=tr`Checking…`;
      now=await desk.look().catch(()=>null)??now;
      draw();
    };
    newest.then(({version})=>{latest=version||tr`none yet`;}).catch(()=>{latest=tr`no answer`;}).finally(()=>draw());
    draw();
    return [box];
  }
  box.innerHTML=`<h2>${tr`Windows app`}</h2>
    <div><span role="status">${tr`Reading the version…`}</span><a class="soft" href="/client/${SETUP}" download hidden>${tr`Download`}</a></div>
    <small class="dt-phone" hidden>${tr`Open this page on a Windows computer to download it.`}</small>
    <ol hidden><li>${tr`Download the file, then double-click ${SETUP}.`}</li><li>${tr`If Windows shows a warning, stop the installation.`}</li><li>${tr`It opens by itself after the setup, with the character on your desktop. New versions download by themselves, and one click installs them.`}</li></ol>`;
  const [state]=box.querySelectorAll("span"),rest=box.querySelectorAll("[hidden]");
  newest.then(({version,size})=>{
    state.textContent=version?`${tr`Version ${version}`} · ${Math.round(size/1048576)} MB`:tr`Installer unavailable. Nothing downloaded. Check later.`;
    if(version)for(const part of rest)part.hidden=false;
  }).catch(()=>{state.textContent=tr`Version unavailable. Status unknown. Reopen Settings later.`;});
  return [box];
}
