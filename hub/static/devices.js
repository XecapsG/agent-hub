// The part Devices of the settings: which devices are signed in, and how another one gets in. Only with `sign_in: device`, when the
// server puts a mark into the page. hub/devices.py keeps the list.
import {say,tr} from "./lang.js";
import {ago,answer,esc,when} from "./ui.js";
const HERE=document.querySelector('meta[name="sign-in"]')?.content==="device";

if(HERE){
  // Whoever is no longer signed in, because another device or the terminal removed this one, sees the sign-in page at once.
  const plain=window.fetch;
  window.fetch=async(...request)=>{
    const answer=await plain.apply(window,request);
    if(answer.status===401)location.replace("/login"+location.hash);
    return answer;
  };
}

async function ask(body){
  return answer(fetch("/login/devices",body&&{method:"POST",headers:{"Content-Type":"application/json","X-Hub":"1"},body:JSON.stringify(body)}),tr`That did not work. Please try again.`);
}
// Four light fields around the code belong to it.
const picture=rows=>`<svg viewBox="-4 -4 ${rows.length+8} ${rows.length+8}" role="img" aria-label="${tr`QR code of the link`}"><path fill="#fff" d="M-4-4h${rows.length+8}v${rows.length+8}h-${rows.length+8}z"/><path d="${
  rows.map((row,y)=>row.map((dark,x)=>dark?`M${x} ${y}h1v1h-1z`:"").join("")).join("")}"/></svg>`;

function part(){
  const box=document.createElement("section");
  box.id="devices";
  box.innerHTML=`<h2>${tr`Devices`}</h2><small>${tr`The Hub knows a device by a random key in its browser, not by the computer. In another browser, or after clearing the browser’s data, sign in again.`}</small>
    <ul></ul><div class="dv-new" hidden></div><div class="dv-do"><button type="button" class="soft" data-do="add">${tr`Add a device`}</button><button type="button" class="soft" data-do="leave">${tr`Sign out everywhere`}</button></div><small role="status"></small>`;
  const list=box.querySelector("ul"),fresh=box.querySelector(".dv-new"),said=box.querySelector("[role=status]");
  let timer=0,poll=0,before=null,issued;
  const run=action=>async event=>{
    said.textContent="";
    try{await action(event);}catch(error){said.textContent=error.message;}
  };
  // What throws somebody out asks once more, on the button itself.
  const sure=(button,action)=>{
    const words=button.textContent;
    let timer;
    const reset=()=>{delete button.dataset.sure;button.textContent=words;};
    button.onclick=run(async()=>{
      if(!button.dataset.sure){
        button.dataset.sure="1";button.textContent=tr`Click again`;
        timer=setTimeout(reset,4000);
        return;
      }
      clearTimeout(timer);reset();
      button.disabled=true;
      try{await action();}finally{button.disabled=false;}
    });
  };
  function draw({devices}){
    list.innerHTML=devices.map(d=>`<li data-id="${d.id}"><button type="button" class="dv-name" title="${tr`Rename`}">${esc(say(d.name))}</button>
      <small title="${esc(tr`First signed in: ${when(d.made)}`)}">${d.here?tr`This device · in use`:tr`Used ${ago(d.used)}`}</small><button type="button" class="soft">${tr`Remove`}</button></li>`).join("");
    for(const row of list.children){
      const id=Number(row.dataset.id),[name,remove]=row.querySelectorAll("button");
      name.onclick=()=>{
        const field=document.createElement("input");
        field.value=name.textContent;field.maxLength=40;field.setAttribute("aria-label",tr`Name of the device`);
        name.replaceWith(field);field.select();
        let done=false;
        const end=save=>{if(done)return;done=true;if(!save||!field.value.trim()||field.value.trim()===name.textContent){said.textContent="";field.replaceWith(name);return;}
          field.readOnly=true;
          run(async()=>{
            try{
              const result=await ask({op:"name",id,name:field.value.trim()});
              // Another name can be open by now. Only replace the field we saved.
              const saved=result.devices.find(d=>d.id===id);
              if(!saved){row.remove();return;}
              name.textContent=say(saved.name);
              field.replaceWith(name);
            }catch(error){field.readOnly=done=false;throw error;}
          })();
        };
        field.onblur=()=>end(true);
        field.onkeydown=event=>{
          if(event.key==="Enter")end(true);
          if(event.key==="Escape"){event.preventDefault();event.stopPropagation();end(false);}
        };
      };
      sure(remove,async()=>{
        const mine=devices.find(d=>d.id===id)?.here,left=await ask({op:"remove",id});
        if(mine)location.replace("/login");else draw(left);
      });
    }
  }
  const closed=()=>{const dialog=box.closest("dialog");return !box.isConnected||!!dialog&&!dialog.open;};
  // While a link waits, look whether somebody has used it.
  async function look(n){
    clearTimeout(timer);
    if(n!==poll||closed())return;
    if(document.hidden){timer=setTimeout(()=>look(n),3000);return;}
    const now=await ask().catch(()=>null);
    if(n!==poll||closed())return;
    if(!now||now.waiting&&now.issued===issued){timer=setTimeout(()=>look(n),3000);return;}
    const added=now.devices.find(d=>!before.has(d.id));
    fresh.hidden=true;fresh.innerHTML="";
    said.textContent=added?tr`Added: ${say(added.name)}`:tr`This link no longer works.`;
    draw(now);
  }
  box.querySelector("[data-do=add]").onclick=run(async()=>{
    const n=++poll;
    clearTimeout(timer);
    try{
      const seen=await ask();
      if(n!==poll||closed())return;
      const made=await ask({op:"add"});
      if(n!==poll||closed())return;
      issued=made.issued;
      before=new Set(seen.devices.map(d=>d.id));
      fresh.innerHTML=`${made.qr?picture(made.qr):""}<div><p>${tr`Open the link on the new device or scan the code. It works once, for ${made.minutes} minutes, and a new one ends the one before.`}</p>
        <div class="dv-link"><input readonly aria-label="${tr`One-time link`}" value="${esc(made.link)}"><button type="button" class="soft">${tr`Copy`}</button></div>
        <p>${tr`Or open <b>${esc(location.host+"/login")}</b> and type the code`}</p><strong>${esc(made.code)}</strong></div>`;
      fresh.hidden=false;
      const field=fresh.querySelector("input"),copy=fresh.querySelector("button");
      copy.onclick=run(async()=>{field.select();await navigator.clipboard.writeText(made.link);copy.textContent=tr`Copied`;});
      timer=setTimeout(()=>look(n),3000);
    }catch(error){
      if(n!==poll||closed())return;
      if(!fresh.hidden)timer=setTimeout(()=>look(n),3000);
      throw error;
    }
  });
  sure(box.querySelector("[data-do=leave]"),async()=>{await ask({op:"leave"});location.replace("/login");});
  run(async()=>draw(await ask()))();
  return box;
}

export const devicesRow=()=>HERE?[part()]:[];
