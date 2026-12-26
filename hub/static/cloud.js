import {tr} from "./lang.js";
import {bytes,esc,when} from "./ui.js";

const errors={
  login:tr`Connect Google again.`,denied:tr`Sign-in was denied.`,expired:tr`The code expired. Connect again.`,
  google:tr`Google could not complete the request. Check your connection and client details.`,free:tr`Less than 20 GB is free in Google Drive.`,
  daily:tr`Upload stopped by the 5 GB daily limit.`,large:tr`The backup is over 25 GB. Check the list.`,
  source:tr`Check that the second copy and other files are complete and readable.`,disk:tr`Check the backup disk and local files.`,
  restic:tr`Encrypted backup failed locally. Check restic and the recovery key.`,verify:tr`Cloud and local files differ. Check the backup folder.`,
  delete:tr`Cleanup stopped because it would remove over a third of the files.`,settings:tr`Check cloud copy settings.`,
  key:tr`Save the recovery key and check the last group.`,paused:tr`Cloud copy is paused.`
};
const button=(action,text)=>`<button type="button" class="soft" data-cloud-action="${action}">${text}</button>`;

export function cloudRow(){
  if(!document.documentElement.dataset.cloud)return [];
  const box=document.createElement("details");
  box.id="cloud";
  box.innerHTML=`<summary>${tr`Cloud copy`}</summary><div></div><small role="status"></small>`;
  const panel=box.querySelector("div"),note=box.querySelector("small");
  let generation=0,timer,busy=false;
  function clear(){
    generation++;
    clearTimeout(timer);
    panel.replaceChildren();
    note.textContent="";
    busy=false;
  }
  box.ontoggle=()=>{
    clear();
    if(box.open)run("status");
  };
  document.getElementById("sheet").addEventListener("close",clear,{once:true});

  async function run(action,extra={}){
    if(busy)return;
    const current=generation;
    busy=true;
    note.textContent=tr`Checking cloud copy…`;
    try{
      const response=await fetch("/api/cloud",{method:"POST",headers:{"X-Hub":"1","Content-Type":"application/json"},
        body:JSON.stringify({action,...extra})});
      if(!response.ok)throw Error();
      const s=await response.json();
      if(current!==generation||!box.isConnected)return;
      note.textContent="";
      if(s.fault){note.textContent=errors[s.fault];return;}
      if(s.code||s.wait){
        if(s.code)panel.innerHTML=`<strong>${esc(s.code)}</strong><div>${button("copy",tr`Copy code`)}
          <a href="https://www.google.com/device" target="_blank" rel="noreferrer">${tr`Enter the code at Google`}</a></div>${button("disconnect",tr`Disconnect`)}`;
        timer=setTimeout(()=>{if(box.isConnected&&box.open)run("poll",{id:s.id||extra.id});},2000);
        return;
      }
      if(s.key){
        panel.innerHTML=`<small>${tr`Keep this key somewhere separate. You need it to restore your files. Uploads start only after you confirm it.`}</small>
          <code></code><div>${button("copy",tr`Copy key`)}${button("save",tr`Save as file`)}${button("status",tr`Hide key`)}</div>
          ${s.confirmed?"":`<label>${tr`Type the last group`}<input name="last" autocomplete="off" maxlength="8" spellcheck="false"></label>${button("confirm",tr`I saved it. Check the key`)}`}`;
        panel.querySelector("code").textContent=s.key;
        return;
      }
      const link=(where,text)=>`<a href="https://console.cloud.google.com/${where}" target="_blank" rel="noreferrer">${text}</a>`;
      const key=button("show",s.shown?tr`Show recovery key again`:tr`Show recovery key`)+(s.confirmed?"":"<small>"+errors.key+"</small>");
      const facts=[[tr`Last good copy`,s.good?when(s.good)+" · "+bytes(s.size):"—"],[tr`Drive used`,s.limit?bytes(s.usage)+" / "+bytes(s.limit):"—"],
        [tr`Next copy`,s.paused?errors.paused:s.next?when(s.next):"—"],...s.skipped?[[tr`Files left out`,tr`${s.skipped}, since ${when(s.skipped_since)}`]]:[],...errors[s.error]?[[tr`Last error`,errors[s.error]]]:[]];
      panel.innerHTML=s.connected?`<small>${tr`Google connected`}</small><dl>${facts.map(([name,value])=>`<dt>${name}</dt><dd>${value}</dd>`).join("")}</dl>${key}
        <div>${s.paused?button("resume",tr`Resume backup`):button("pause",tr`Pause backup`)}${button("disconnect",tr`Disconnect`)}</div>`
      :`<small>${tr`An encrypted copy goes to your own Google Drive every day. You set it up once, in about ten minutes.`}</small>${errors[s.error]?`<small>${errors[s.error]}</small>`:""}<ol>
        <li>${tr`Save the recovery key.`} ${key}</li>
        <li>${link("apis/library/drive.googleapis.com",tr`Enable the Google Drive API`)}${tr`. Without a project, make one first. Any name will do.`}</li>
        <li>${link("auth/audience",tr`Open the Audience page`)}${tr`. Choose External, then press Publish app. In Testing the sign-in ends after seven days.`}</li>
        <li>${link("auth/clients",tr`Create a client`)}${tr`. Choose the type TVs and Limited Input devices.`}</li>
        <li>${tr`Fill in both values here, then connect.`}<label>${tr`Client ID`}<input name="client_id" autocomplete="off" spellcheck="false"></label>
        <label>${tr`Client secret`}<input name="client_secret" type="password" autocomplete="new-password"></label>${button("connect",tr`Connect`)}</li></ol>`;
      panel.dataset.shown=String(s.shown);
    }catch{
      if(current===generation)note.textContent=tr`That did not work. Please try again.`;
    }finally{if(current===generation)busy=false;}
  }
  panel.onclick=async event=>{
    const op=event.target.dataset.cloudAction;
    if(!op||(busy&&op!=="status"))return;  // Hide the key even during a slow check.
    const value=name=>panel.querySelector('input[name="'+name+'"]').value.trim();
    if(op==="copy"){
      try{await navigator.clipboard.writeText(panel.querySelector("strong,code").textContent);note.textContent=tr`Copied`;}
      catch{note.textContent=tr`Select the text to copy it.`;}
    }else if(op==="save"){
      const link=document.createElement("a");
      link.href=URL.createObjectURL(new Blob([panel.querySelector("code").textContent],{type:"text/plain"}));
      link.download="recovery-key.txt";link.click();
      setTimeout(()=>URL.revokeObjectURL(link.href),30000);
    }else if(op==="status"){
      clear();
      run(op);
    }else if(op==="show"){
      const again=panel.dataset.shown==="true";
      if(!again||window.confirm(tr`Show the recovery key again now?`))run(op,{again});
    }else if(op==="connect"){
      run(op,{client_id:value("client_id"),client_secret:value("client_secret")});
      panel.querySelector("input[type=password]").value="";
    }else if(op==="confirm")run(op,{last:value("last")});
    else if(op!=="disconnect"||window.confirm(tr`Forget the sign-in? All files will stay in Drive.`)){
      clearTimeout(timer);run(op);
    }
  };
  return [box];
}
