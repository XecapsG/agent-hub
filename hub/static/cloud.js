import {tr} from "./lang.js";
import {age,bytes,esc,when} from "./ui.js";

const errors={
  kind:tr`Wrong app type. Not connected. Create a web application.`,file:tr`Wrong app file. Nothing imported. Choose the Google JSON file just downloaded.`,address:tr`App missing the address above. Not connected. Add it to the app’s redirect addresses.`,
  api:tr`Google Drive API disabled. Backup incomplete. Press Enable.`,
  login:tr`Cloud connection expired. Backup unconfirmed. Reconnect Google Drive.`,denied:tr`Sign-in denied. No connection made. Check account access.`,expired:tr`Code expired. No connection made. Reconnect Google Drive.`,
  google:tr`Cloud request failed. Result unknown. Check the network.`,free:tr`Cloud space low. Backup incomplete. Check that 20 GB would remain free after backup.`,
  daily:tr`Upload stopped at the 5 GB daily limit. Wait for the limit to reset.`,large:tr`Backup exceeds 25 GB. Nothing uploaded. Check the list.`,
  large_history:tr`Old and new files exceed 25 GB. Backup incomplete. Review retained copies with the host controller.`,
  full:tr`Local disk full. Backup incomplete. Check free space.`,
  source:tr`Backup check failed. Completeness unknown. Check that the second copy and other files are readable.`,disk:tr`Local files unreadable. Backup incomplete. Check the backup disk.`,
  restic:tr`Local encrypted backup failed. Copy unconfirmed. Check restic and the recovery key.`,verify:tr`Cloud and local files differ. Backup unconfirmed. Check the backup folder.`,
  delete:tr`Over a third of files marked for cleanup. Cleanup stopped. Check the file list.`,settings:tr`Cloud backup failed. Result unconfirmed. Check cloud backup settings.`,
  restore_key:tr`Local key unavailable. Backup incomplete. Restore the local key file from the original key. Never share it.`,
  key:tr`Recovery key unconfirmed. Backup not started. Check the last group of the saved key.`,paused:tr`Cloud copy is paused.`
};
// Google sends the owner back to the page with an answer in the address. ultra.js takes it out of there at once.
let answer=null;
export const cameBack=found=>{answer=found;};
const button=(action,text)=>`<button type="button" class="soft" data-cloud-action="${action}">${text}</button>`;

const HERE=document.documentElement.dataset;
const send=body=>fetch("/api/cloud",{method:"POST",headers:{"X-Hub":"1","Content-Type":"application/json"},body:JSON.stringify(body)});
// The last good copy, or what is wrong with it, for the first screen of the settings.
export async function backupLine(){
  if(!HERE.cloud)return tr`No cloud copy is set up here`;
  const response=await send({action:"status"});
  if(!response.ok)throw response;
  const s=await response.json(),wrong=errors[s.fault||s.error]||s.connected&&s.late&&tr`No new cloud copy for three days`;
  if(wrong)return {wrong:true,text:wrong};
  if(!s.connected)return tr`The cloud copy is not connected`;
  return s.paused?{wrong:true,text:errors.paused}:tr`Cloud copy: ${s.good?age(s.good):tr`none yet`}`;
}
export function backupPart(){
  const box=document.createElement("section");
  if(!HERE.cloud){box.innerHTML=`<p>${tr`No cloud copy is set up here`}</p>`;return [box];}
  box.id="cloud";
  box.innerHTML=`<div></div><small role="status"></small>`;
  const panel=box.querySelector("div"),note=box.querySelector("small");
  let generation=0,timer,busy=false;
  function clear(){
    generation++;
    clearTimeout(timer);
    panel.replaceChildren();
    note.textContent="";
    busy=false;
  }
  document.getElementById("sheet").addEventListener("close",clear,{once:true});

  async function run(action,extra={},following=false,said=""){
    if(busy)return;
    clearTimeout(timer);
    const current=++generation;
    const later=(op,data)=>{timer=setTimeout(()=>{
      if(current===generation&&box.isConnected)run(op,data,true);
    },2000);};
    const picker=panel.querySelector('input[name="app"]');
    if(picker)picker.disabled=true;
    busy=true;
    note.textContent=tr`Checking cloud copy…`;
    try{
      const response=await send({action,...extra});
      if(!response.ok)throw response;
      const s=await response.json();
      if(current!==generation||!box.isConnected)return;
      note.textContent="";
      if(s.fault){
        note.textContent=errors[s.fault];
        if(following&&s.fault==="google")later("status");
        // Another tab may have shown the key first. Refresh the button and require a fresh click.
        if(action==="show"&&!extra.again&&s.fault==="key")setTimeout(()=>{if(current===generation)run("status");});
        if(action==="return")setTimeout(()=>{if(current===generation)run("status",{},false,errors[s.fault]);});
        return;
      }
      if(s.go){
        // In a program the page of Google opens in the browser, and this one stays. So keep looking.
        note.textContent=tr`Press Allow on Google's page. It then brings you back here.`;
        if(s.go.startsWith("https://accounts.google.com/"))location.assign(s.go);
        later("status");
        return;
      }
      if(s.away&&!said){
        // A reopened panel can still start over while another browser finishes sign-in.
        later("status");
        if(following&&panel.firstChild){note.textContent=tr`Press Allow on Google's page. It then brings you back here.`;return;}
      }
      if(s.code||s.wait){
        if(s.code)panel.innerHTML=`<strong>${esc(s.code)}</strong><div>${button("copy",tr`Copy code`)}
          <a href="https://www.google.com/device" target="_blank" rel="noreferrer">${tr`Enter the code at Google`}</a></div>${button("disconnect",tr`Disconnect`)}`;
        later("poll",{id:s.id||extra.id});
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
        [tr`Next copy`,s.paused?errors.paused:s.next?when(s.next):"—"],...s.skipped?[[tr`Files left out`,tr`${s.skipped}, since ${when(s.skipped_since)}`]]:[],...errors[s.error]?[[tr`Last error`,errors[s.error]+(s.error==="api"?" "+link("apis/library/drive.googleapis.com?project="+encodeURIComponent(s.project),tr`Enable the Google Drive API`):"")]]:[]];
      const fields=`<label>${tr`Client ID`}<input name="client_id" autocomplete="off" spellcheck="false"></label>
        <label>${tr`Client secret`}<input name="client_secret" type="password" autocomplete="new-password"></label>`;
      // Google's Personal mode: only the owner can use such an app, so nothing has to be published or checked.
      const own=`<li>${link("auth/overview/personal",tr`Open Google's page for personal apps`)}${tr`. Create a new project and choose the type Web application.`}</li>
        <li>${tr`Put this address into Authorized redirect URIs, press Continue, then Download JSON.`}<code>${esc(s.back)}</code>${button("copy",tr`Copy the address`)}</li>
        <li><label>${tr`Choose the file you just downloaded`}<input name="app" type="file"></label></li>`;
      panel.innerHTML=s.connected?`<small>${tr`Google connected`}</small><dl>${facts.map(([name,value])=>`<dt>${name}</dt><dd>${value}</dd>`).join("")}</dl>${key}
        <div>${s.paused?button("resume",tr`Resume copy`):button("pause",tr`Pause copy`)}${button("disconnect",tr`Disconnect`)}</div>`
      :`<small>${tr`Every day your key files go to your own Google Drive, encrypted. You set it up once.`}</small>${errors[s.error]?`<small>${errors[s.error]}</small>`:""}<ol>
        <li>${s.confirmed?tr`Recovery key confirmed.`:tr`Save the recovery key.`} ${key}</li>${s.client?s.web?`
        <li>${link("apis/library/drive.googleapis.com?project="+encodeURIComponent(s.project),tr`Enable the Google Drive API`)}${tr`: press Enable. Nothing to do if it is already on.`}</li>
        <li>${button("connect",tr`Connect`)}</li>`:`
        <li>${tr`Google settings saved. If Google denies access, first check the Publish app option.`} ${link("auth/audience",tr`Open the Audience page`)}</li>
        <li>${button("connect",tr`Connect`)}</li>`:own}</ol>
        <details><summary>${s.client?tr`Use another Google app`:tr`Connect with a client ID and secret`}</summary>${s.client?`<ol>${own}</ol>`:""}${fields}${button("typed",tr`Connect`)}</details>`;
      note.textContent=said;
      panel.dataset.shown=String(s.shown);
    }catch(error){
      if(current!==generation)return;
      note.textContent=tr`Action incomplete. Result unknown. Check the latest record.`;
      // Read back the outcome after a dropped poll. Never repeat a change.
      if(error?.status>=400&&error.status<500)return;
      if(action==="return"||following)later("status");
    }finally{
      if(current===generation)busy=false;
      if(picker)picker.disabled=false;
    }
  }
  panel.onclick=async event=>{
    const op=event.target.dataset.cloudAction;
    if(!op||(busy&&op!=="status"))return;  // Hide the key even during a slow check.
    const value=name=>panel.querySelector('input[name="'+name+'"]').value.trim();
    if(op==="copy"){
      try{await navigator.clipboard.writeText(panel.querySelector("strong,code").textContent);note.textContent=tr`Copied`;}
      catch{note.textContent=tr`Copy failed. Original kept. Select the text to copy it.`;}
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
    }else if(op==="connect")run(op);
    else if(op==="typed"){
      for(const name of ["client_id","client_secret"]){
        if(!value(name)){
          note.textContent=(name==="client_id"?tr`Client ID`:tr`Client secret`)+" · "+tr`Required field empty. Nothing submitted. Fill in this field.`;
          panel.querySelector('input[name="'+name+'"]').focus();
          return;
        }
      }
      run("connect",{client_id:value("client_id"),client_secret:value("client_secret")});
      panel.querySelector("input[type=password]").value="";
    }else if(op==="confirm")run(op,{last:value("last")});
    else if(op!=="disconnect"||window.confirm(tr`Forget the sign-in? All files will stay in Drive.`)){
      clearTimeout(timer);run(op);
    }
  };
  panel.onchange=async event=>{
    const file=event.target.name==="app"&&event.target.files[0];
    if(!file)return;
    event.target.value="";
    if(busy)return;
    const current=++generation;
    const content=file.size<20000?await file.text().catch(()=>""):"";
    if(current===generation&&box.isConnected)run("app",{file:content});
  };
  const found=answer;
  answer=null;
  if(found)run("return",found);else run("status");
  return [box];
}
