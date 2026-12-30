import {say,tr} from "./lang.js";
import {answer,esc,when} from "./ui.js";

// What each one may do here, see `role` in hub/providers.py.
const roles={controller:tr`Can be a controller`,"stand-in":tr`Can be a controller`,helper:tr`Helper only`};
const steps={missing:tr`Install from the official site. Sign in at the server terminal`,out:tr`Sign in at the server terminal`,ready:tr`Switch accounts or sign in again`,empty:tr`Switch accounts or sign in again`,unknown:tr`For sign-in, run at the server terminal`};
function external(label,url){
  return '<a href="'+esc(url)+'" target="_blank" rel="noopener noreferrer">'+esc(label)+' ↗</a>';
}
async function list(verify){
  return answer(fetch("/controller/accounts",{method:"POST",mode:"same-origin",referrerPolicy:"same-origin",
    headers:{"X-Hub":"1","Content-Type":"application/json"},body:JSON.stringify({verify}),cache:"no-store",
    redirect:"error",signal:AbortSignal.timeout?.(15000)}),tr`Accounts unavailable. Sign-in unconfirmed. Check the live Hub.`);
}
export async function accountsPage(){
  const root=document.createElement("div");
  root.className="accounts-page";
  root.innerHTML=`<section class="card stack welcome" hidden><h2>${tr`Connect an AI`}</h2>
      <p>${tr`Use your server AI accounts. Connect Claude first. Where supported, choose Claude or Codex as controller.`}</p>
      <ol><li>${tr`Use the official link to install the client on this server.`}</li><li>${tr`Run the card’s sign-in command in the server terminal.`}</li><li>${tr`Press “Check again”.`}</li></ol></section>
    <section class="card stack" hidden><b>${tr`Start the services of your chats:`}</b><div class="starts"></div></section>
    <section>
    <div class="section-head"><h2>${tr`Providers`}</h2><button class="primary verify">${tr`Check again`}</button></div>
    <p>${tr`Choose a provider. Sign in at the server terminal. Website sign-in covers only the website.`}</p>
    <p class="meta" role="status"></p>
    <div class="grid provider-list"></div></section>
    <section class="card stack"><h2>${tr`Accounts and assignments`}</h2>
      <p>${tr`Sign-in verifies identity only. Check balances, models, project access and task budgets separately. Never enter passwords, codes or API keys here.`}</p>
      <p>${tr`Hub sign-in grants browser access. AI sign-in lets this server use your account under your provider’s terms and fees.`}</p>
      <p>${tr`Signing in keeps your controller. Set each role’s model, effort and context in`} <a href="#rules">${tr`Rules → Assignment settings`}</a>${tr`. `}</p>
    </section>`;
  const verify=root.querySelector(".verify"),status=root.querySelector("[role=status]");
  const starts=root.querySelector(".starts");
  let settingUp=false;
  async function load(check){
    starts.parentElement.hidden=true;
    verify.disabled=true;
    status.textContent=check?tr`Asking the clients…`:tr`Checking the clients…`;
    try{
      const data=await list(check);
      const grid=root.querySelector(".provider-list");
      const open=new Set([...grid.querySelectorAll("details[open]")].map(d=>d.dataset.provider));
      grid.replaceChildren();
      for(const provider of data.providers){
        const card=document.createElement("article");
        card.className="card provider-card";
        const [name,url]=provider.portal,empty=provider.phase==="empty";
        const state=empty?tr`Quota used up`+(provider.until?" · "+tr`resets ${when(provider.until)}`:""):say(provider.state);
        card.dataset.phase=provider.phase;
        const command='<div class="command"><code></code><button type="button">'+tr`Copy command`+'</button></div>';
        const help=`<p class="meta">${esc(say(provider.help))}</p>`;
        card.innerHTML=`<div class="row"><small>${esc(say(provider.company))}</small><span class="pill" data-connected="${provider.phase==="ready"}">${esc(state)}</span></div>
          <h3>${esc(say(provider.name))}</h3><p class="meta">${provider.installed?tr`Installed`:tr`Not found`} · ${esc(say(provider.billing))}</p>
          <p><b>${roles[provider.role]}</b></p><p>${esc(say(provider.does))}</p>
          ${provider.phase==="ready"?`<details data-provider="${esc(provider.id)}"${open.has(provider.id)?" open":""}><summary>${steps.ready}</summary>${help}${command}</details>`:
            `${help}<small class="next">${steps[provider.phase]}</small>${command}`}
          <div class="row">${external(say(name),url)}${provider.installed?"":external(tr`Install page`,provider.install)}${external(tr`Setup guide`,provider.guide)}</div>`;
        if(provider.login==="unknown"){
          const explain=document.createElement("small");
          explain.textContent=tr`Sign-in unconfirmed. No second sign-in attempted. Check the original terminal.`;
          card.querySelector(".next").before(explain);
        }
        const button=card.querySelector("button"),code=card.querySelector("code");
        code.textContent=provider.command;
        button.onclick=async()=>{
          try{await navigator.clipboard.writeText(provider.command);button.textContent=tr`Copied`;}
          catch{
            const range=document.createRange();range.selectNodeContents(code);
            const selection=window.getSelection();selection.removeAllRanges();selection.addRange(range);
            button.textContent=tr`Copy failed. Original kept. Copy it manually.`;
          }
        };
        grid.append(card);
      }
      root.querySelector(".welcome").hidden=!data.alone;
      const lead=data.providers.find(p=>p.role==="controller");
      root.querySelector(".welcome li").hidden=!!lead?.installed;
      if(data.alone)settingUp=true;
      starts.parentElement.hidden=!(settingUp&&data.start.length&&lead?.phase==="ready");
      starts.innerHTML=data.start.map(line=>`<code>${esc(line)}</code>`).join("");
      status.textContent=(check?tr`Available sign-ins checked`:tr`Installation check only`)+" · "+when(data.at);
    }catch(e){if(e.away&&!check)throw e;status.textContent=e.name==="Error"?e.message:tr`Check failed. Status unknown. Try again later.`;}
    finally{verify.disabled=false;}
  }
  verify.onclick=()=>load(true);
  await load(false);
  load(true);
  return root;
}
