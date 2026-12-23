import {say,tr} from "./lang.js";
import {esc,when} from "./ui.js";

// What each one may do here, see `role` in hub/providers.py.
const roles={controller:tr`Can run your chats`,"stand-in":tr`Helper, can also stand in`,helper:tr`Helper only`};
const steps={missing:tr`Install the program from its official page, then sign in from a terminal on the server`,out:tr`Next: sign in from a terminal on the server`,ready:tr`To change the account or sign in again`,empty:tr`To change the account or sign in again`,unknown:tr`To sign in, run this in a terminal on the server`};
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
  root.innerHTML=`<section class="card stack welcome" hidden><h2>${tr`Connect your AI first`}</h2>
      <p>${tr`The Hub brings no AI of its own. It uses the accounts that you sign in to on this server. Today only Claude can run a chat, so connect it first, or nobody answers. The others can wait.`}</p>
      <ol><li>${tr`Open the install page on the card below and install the program on this server.`}</li><li>${tr`Copy the sign-in command from the card, run it in a terminal on the server and follow what it says.`}</li><li>${tr`Come back and press “Check again”.`}</li><li>${tr`Start the services of your chats:`}<div class="starts"></div></li></ol></section>
    <section>
    <div class="section-head"><h2>${tr`Providers`}</h2><button class="primary verify">${tr`Check again`}</button></div>
    <p>${tr`Pick a provider, then finish the official sign-in in a terminal on the server. Signing in on a website only covers that website, not the server.`}</p>
    <p class="meta" role="status"></p>
    <div class="grid provider-list"></div></section>
    <section class="card stack"><h2>${tr`Accounts and assignments`}</h2>
      <p>${tr`Signing in only proves who you are. Balance, available models, project permissions and the budget of a task are checked separately. Never enter passwords, codes or API keys here.`}</p>
      <p>${tr`Signing in to the Hub and signing in to an AI are two things. The first lets this browser in. The second lets this server use your account. Each provider has its own terms and costs, which are between you and them.`}</p>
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
        const [name,url]=provider.portal,empty=provider.phase==="empty";
        const state=empty?tr`Quota used up`+(provider.until?" · "+tr`resets ${when(provider.until)}`:""):say(provider.state);
        card.dataset.phase=provider.phase;
        card.innerHTML=`<div class="row"><small>${esc(say(provider.company))}</small><span class="pill" data-connected="${provider.phase==="ready"}">${esc(state)}</span></div>
          <h3>${esc(say(provider.name))}</h3><p class="meta">${provider.installed?tr`Installed`:tr`Not found`} · ${esc(say(provider.billing))}</p>
          <p><b>${roles[provider.role]}</b></p><p>${esc(say(provider.does))}</p>
          <p class="meta">${esc(say(provider.help))}</p>
          <small class="next">${steps[provider.phase]}</small>
          <div class="command"><code></code><button type="button">${tr`Copy command`}</button></div>
          <div class="row">${external(say(name),url)}${provider.installed?"":external(tr`Install page`,provider.install)}${external(tr`Setup guide`,provider.guide)}</div>`;
        if(provider.state==="Not confirmed"){
          const explain=document.createElement("small");
          explain.textContent=tr`The workbench cannot confirm this sign-in. Check in a terminal where you already use the tool before you sign in again.`;
          card.querySelector(".next").before(explain);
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
      root.querySelector(".welcome").hidden=!data.alone;
      root.querySelector(".starts").innerHTML=data.start.map(line=>`<code>${esc(line)}</code>`).join("");
      status.textContent=(check?tr`Checked every sign-in that can be checked`:tr`Only checked which clients are installed`)+" · "+when(data.at);
    }catch(e){status.textContent=e.name==="Error"?e.message:tr`Cannot check right now. Please try again later.`;}
    finally{verify.disabled=false;}
  }
  verify.onclick=()=>load(true);
  await load(false);
  load(true);
  return root;
}
