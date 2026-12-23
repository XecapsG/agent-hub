import {say,tr} from "./lang.js";
import {esc,when} from "./ui.js";

const portal={
  codex:["ChatGPT","https://chatgpt.com/"],
  claude:["Claude","https://claude.ai/"],
  neon:["Antigravity","https://antigravity.google/"],
  grok:["Grok","https://grok.com/"],
  deepseek:[tr`DeepSeek platform`,"https://platform.deepseek.com/"]
};
function external(label,url){
  return '<a href="'+esc(url)+'" target="_blank" rel="noopener noreferrer">'+esc(label)+' ↗</a>';
}
async function list(verify){
  const response=await fetch("/controller/accounts",{method:"POST",mode:"same-origin",referrerPolicy:"same-origin",
    headers:{"X-Hub":"1","Content-Type":"application/json"},body:JSON.stringify({verify}),cache:"no-store",
    redirect:"error",signal:AbortSignal.timeout?.(15000)});
  const data=await response.json();
  if(!response.ok)throw Error(say(data.error)||tr`Signing in to accounts works only on the live workbench.`);
  return data;
}
export async function accountsPage(){
  const root=document.createElement("div");
  root.className="accounts-page";
  root.innerHTML=`<section>
    <div class="section-head"><h2>${tr`Providers`}</h2><button class="primary verify">${tr`Check sign-in`}</button></div>
    <p>${tr`Pick a provider, then finish the official sign-in in a terminal on the server. Signing in on a website only covers that website, not the server.`}</p>
    <p class="meta" role="status"></p>
    <div class="grid provider-list"></div></section>
    <section class="card stack"><h2>${tr`Accounts and assignments`}</h2>
      <p>${tr`Signing in only proves who you are. Balance, available models, project permissions and the budget of a task are checked separately. Never enter passwords, codes or API keys here.`}</p>
      <p>${tr`A new account does not move existing Codex chats to another provider. To set which role uses which model, effort and context, go to`} <a href="#rules">${tr`Rules → Assignment settings`}</a>${tr`. `}</p>
    </section>`;
  const verify=root.querySelector(".verify"),status=root.querySelector("[role=status]");
  async function load(check){
    verify.disabled=true;
    status.textContent=check?tr`Asking the clients…`:tr`Checking the clients…`;
    try{
      const data=await list(check);
      const grid=root.querySelector(".provider-list");
      grid.replaceChildren();
      for(const provider of data.providers){
        const card=document.createElement("article");
        card.className="card provider-card";
        const [name,url]=portal[provider.id];
        const ok=/^(Signed in|Set up|Connected)/.test(provider.state);
        card.innerHTML=`<div class="row"><small>${esc(say(provider.company))}</small><span class="pill" data-connected="${ok}">${esc(say(provider.state))}</span></div>
          <h3>${esc(say(provider.name))}</h3><p class="meta">${provider.installed?tr`Installed`:tr`Not found`} · ${esc(say(provider.billing))}</p>
          <p>${esc(say(provider.help))}</p>
          <div class="command"><code></code><button type="button">${tr`Copy command`}</button></div>
          <div class="row">${external(name, url)}${external(tr`Setup guide`,provider.guide)}</div>`;
        if(provider.state==="Not confirmed"){
          const explain=document.createElement("small");
          explain.textContent=tr`The workbench cannot confirm this sign-in. Check in a terminal where you already use the tool before you sign in again.`;
          card.querySelector(".command").before(explain);
        }
        const button=card.querySelector("button"),code=card.querySelector("code");
        code.textContent=provider.command;
        button.onclick=async()=>{
          try{await navigator.clipboard.writeText(provider.command);button.textContent=tr`Copied`;}
          catch{
            const range=document.createRange();range.selectNodeContents(code);
            const selection=window.getSelection();selection.removeAllRanges();selection.addRange(range);
            button.textContent=tr`Please copy it by hand`;
          }
        };
        grid.append(card);
      }
      status.textContent=(check?tr`Checked every sign-in that can be checked`:tr`Only checked which clients are installed`)+" · "+when(data.at);
    }catch(e){status.textContent=e.name==="Error"?e.message:tr`Cannot check right now. Please try again later.`;}
    finally{verify.disabled=false;}
  }
  verify.onclick=()=>load(true);
  await load(false);
  return root;
}
