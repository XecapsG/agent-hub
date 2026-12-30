// The language, before anything is drawn: English, or the one chosen on this computer. lang.js reads it from the html element.
{
  const page=document.documentElement,hub=page.dataset.hub,key=hub+"-language";
  let language;
  try{
    language=localStorage.getItem(key);
    // A new language in the settings of the server counts once in every browser. What is chosen on the page afterwards stays.
    const given=page.dataset.language;
    if(given&&localStorage.getItem(key+"-given")!==given){localStorage.setItem(key+"-given",given);localStorage.setItem(key,language=given);}
    if(!["zh","en"].includes(language))language=page.dataset.language||"en";
  }catch(error){language=page.dataset.language||"en";}
  if(language==="zh"){page.lang="zh-CN";page.classList.add("translating");}
  // The words are the largest file and lang.js finds them late, so they are asked for now.
  if(page.classList.contains("translating"))for(const name of (page.dataset.words||"").split(" ").filter(Boolean)){
    const link=document.createElement("link");
    link.rel="modulepreload";link.href=new URL(name,document.currentScript.src).href;
    document.head.append(link);
  }
}
// The page is made of many files. If one does not arrive, say so and load again instead of staying blank.
(()=>{
  const hub=document.documentElement.dataset.hub,key=hub+"-boot",ready=()=>document.documentElement.dataset.ready==="1";
  // The module tree needs both. A reload cannot add them.
  if(!Object.hasOwn||!window.crypto||!window.crypto.randomUUID){
    document.addEventListener("DOMContentLoaded",function(){
      var note=document.createElement("p");
      note.className="boot-note";
      note.setAttribute("role","alert");
      note.textContent=document.documentElement.lang==="en"?
        "Browser out of date or connection insecure. Page not loaded. Open the secure link in an up-to-date browser.":
        "\u6d4f\u89c8\u5668\u8fc7\u65e7\u6216\u8fde\u63a5\u4e0d\u5b89\u5168\uff0c\u672a\u52a0\u8f7d\u9875\u9762\u3002\u8bf7\u7528\u65b0\u7248\u6d4f\u89c8\u5668\u6253\u5f00\u5b89\u5168\u94fe\u63a5\u3002";
      document.documentElement.classList.remove("translating");
      document.body.append(note);
    });
    return;
  }
  // desktop.js puts this aside when the Windows program ends, because the memory of a tab ends with it.
  try{
    const place=hub+"-restart"+(window[hub+"Update"]?"":"-small"),kept=JSON.parse(localStorage.getItem(place));
    if(kept){
      localStorage.removeItem(place);
      for(const [name,value] of Object.entries(kept.items))if(sessionStorage.getItem(name)===null)sessionStorage.setItem(name,value);
      // Straight after a new version the same page opens again. The next morning it is the usual one.
      if(kept.hash&&!location.hash&&Date.now()-kept.at<600000)history.replaceState(null,"",kept.hash);
    }
  }catch(error){/* Nothing was kept. */}
  let tries=0;
  try{tries=Number(sessionStorage.getItem(key))||0;}catch(error){/* Private window: count from zero. */}
  setTimeout(()=>{
    if(ready()){try{sessionStorage.removeItem(key);}catch(error){/* Nothing was kept. */}return;}
    const english=document.documentElement.lang==="en",note=document.createElement("p"),again=document.createElement("button");
    note.className="boot-note";
    note.setAttribute("role","alert");
    document.documentElement.classList.remove("translating");
    note.textContent=english?"Page incomplete. Updates paused. Wait for automatic retry.":"\u9875\u9762\u672a\u52a0\u8f7d\u5b8c\uff0c\u66f4\u65b0\u6682\u505c\u3002\u8bf7\u7b49\u5f85\u81ea\u52a8\u91cd\u8bd5\u3002";
    again.textContent=english?"Try now":"\u73b0\u5728\u91cd\u8bd5";
    again.onclick=()=>location.reload();
    note.append(again);
    document.body.append(note);
    try{sessionStorage.setItem(key,tries+1);}catch(error){/* Retry all the same. */}
    // On a slow network files still come in. Starting again would throw away what is on its way, so it waits until nothing comes any more.
    const come=()=>performance.getEntriesByType("resource").length;
    let had=come();
    const look=()=>{
      if(ready())return note.remove();
      if(come()===had)return location.reload();
      had=come();
      setTimeout(look,8000);
    };
    setTimeout(look,Math.min(30,2+tries*4)*1000);
  },9000);
})();
