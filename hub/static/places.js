// What the page needs at its start from parts that load when they are opened: the address of a setting, the links of a report, and where
// somebody reads on a page.
import {tr} from "./lang.js";
import {esc} from "./ui.js";
import {preview} from "./media.js";
import {toRead} from "./shown.js";

// Reports, cards and chats still carry older addresses of these parts.
const OLD={cloud:"backup",locks:"access","all-rules":"rules"};
const NAMES="language|appearance|access|rules|backup|app|cloud|locks|all-rules";
// [part, project] of an address of the settings, or nothing. "" is the first screen.
export function settingsPath(hash){
  const found=new RegExp(`^#settings(?:/(${NAMES})(?:/([a-z0-9-]+))?)?$`).exec(hash);
  return found&&[OLD[found[1]]||found[1]||"",found[2]||""];
}

// The links of a report, right under its title. A file opens in the same window as a file of a chat.
export const reportLinks=(r,space=r.space,item="")=>r.links?.length?`<div class="rp-ways">${r.links.map((l,n)=>{
  const text=`<b>${l.name?toRead(l.name,space,{item}):tr`Open`}</b>${l.who?`<small>${toRead(l.who,space,{item})}</small>`:""}`;
  if(l.kind==="web")return /^https?:\/\//i.test(l.to)?`<a class="rp-way" href="${esc(l.to)}" target="_blank" rel="noopener noreferrer" title="${esc(l.to)}">${text}<i aria-hidden="true">↗</i></a>`:"";
  return `<button type="button" class="rp-way" ${l.kind==="file"?`data-way="${r.base||"/reports/"+r.id}/link/${n}" data-name="${esc(l.to.split("/").at(-1))}"`:`data-go="${esc(l.to)}"`} title="${esc(l.to)}">${text}</button>`;
}).join("")}</div>`:"";
document.addEventListener("click",e=>{
  const way=e.target.closest?.("[data-way]");
  if(way)preview({name:way.dataset.name,link:true},async signal=>{
    const answer=await fetch(way.dataset.way,{signal,redirect:"error",cache:"no-store"});
    return answer.ok?answer.blob():answer.json();
  });
});

// Where somebody reads: the first row in sight and how far it is from the top, and what they opened. New reports above it do not
// move it, and pages of older ones are read again until it is there.
const nameOf=row=>row.dataset.report?`[data-report="${row.dataset.report}"]`:`.ta-space[data-space="${row.closest(".ta-space").dataset.space}"] [data-message="${row.dataset.message}"]`;
export function placeOf(root){
  const {top,bottom}=root.getBoundingClientRect();
  if(root.matches(".ov-page")){
    const first=root.scrollTop>8&&[...root.querySelectorAll(".ov-task[data-key]")].find(node=>{
      const rect=node.getBoundingClientRect();
      return rect.bottom>top+1&&rect.top<bottom;
    });
    return first?{top:root.scrollTop,taskKey:first.dataset.key,off:first.getBoundingClientRect().top-top}:root.scrollTop;
  }
  const rows=[...root.querySelectorAll("[data-report],[data-message]")].filter(row=>!row.closest(".rp-bare"));
  const first=root.scrollTop>8&&rows.find(row=>row.getBoundingClientRect().bottom>top+1),opened=[];
  for(const card of root.querySelectorAll(".dc-detail[open]"))opened.push(`[data-key="${card.closest("[data-key]").dataset.key}"] .dc-detail`);
  for(const box of root.querySelectorAll(".rp-old[open],.rp-bare[open]"))opened.push("."+[...box.classList].join("."));
  for(const box of root.querySelectorAll(".ta-others[open]"))opened.push(`.ta-space[data-space="${box.closest(".ta-space").dataset.space}"] .ta-others`);
  for(const row of rows){
    if(row.querySelector(".rp-details[open]"))opened.push(nameOf(row)+" .rp-details");
    if(row.querySelector(".ta-said p:not(.clamp)"))opened.push(nameOf(row)+" [data-all]");
    for(const group of row.querySelectorAll(".ta-group[data-full]"))opened.push(`${nameOf(row)} .ta-group:nth-child(${[...group.parentElement.children].indexOf(group)+1}) [data-rest]`);
  }
  return {top:root.scrollTop,row:first?nameOf(first):"",off:first?first.getBoundingClientRect().top-top:0,opened};
}
export async function backTo(root,{top,row,off,opened,taskKey}){
  if(taskKey){
    const task=[...root.querySelectorAll(".ov-task[data-key]")].find(node=>node.dataset.key===taskKey);
    root.scrollTop=task?root.scrollTop+task.getBoundingClientRect().top-root.getBoundingClientRect().top-off:top;
    return !!task;
  }
  const part=row.startsWith(".ta-space")?root.querySelector(row.split(" ")[0]):root;
  for(let n=0;row&&part&&root.isConnected&&n<20&&!root.querySelector(row);n++){
    const older=part.querySelector(".rp-older:not([hidden])");
    if(!older)break;
    if(older.disabled||await older.onclick()===false)return;
  }
  if(!root.isConnected)return;
  for(const name of opened){
    const node=root.querySelector(name);
    if(node?.matches("details"))node.open=true;else node?.click();
  }
  const found=row&&root.querySelector(row);
  root.scrollTop=found?root.scrollTop+found.getBoundingClientRect().top-root.getBoundingClientRect().top-off:top;
  return !!found;
}

export const tabs={reports:tr`Reports`,tasks:tr`Requests`,decide:tr`Decisions`};
export const tabName=tab=>tabs[tab]||tabs.reports;
