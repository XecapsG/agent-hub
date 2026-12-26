import {tr} from "./lang.js";
import {aged,ago,api,contextPercent,esc,reading} from "./ui.js";
import {targets as table} from "./targets.js";

// A session that a project connects itself has its size there.
const roles={manager:tr`Controller`,worker:tr`Worker`,reviewer:tr`Review`};
const providers={claude:"Claude",codex:"Codex"};
const steps=[200,272,300,400,500,600,750,872,1000];
// An agent keeps one size of its own. Only a controller has staff.
const duty=(target,role)=>target.kind==="agent"?"Agent":roles[role];
const kilo=n=>n>=1000000?n/1000000+"M":Math.round(n/1000)+"K";

function choices(row){
  const sizes=new Set(steps.map(k=>k*1000).filter(n=>n>=row.min&&n<=row.max));
  sizes.add(row.size).add(row.default);
  return [...sizes].sort((a,b)=>a-b).map(n=>
    `<option value="${n}"${n===row.size?" selected":""}>${kilo(n)}${n===row.default?(" · "+tr`Default`):""}</option>`).join("");
}
function usage(live,target){
  if(!live)return target.kind==="agent"?tr`Usage shows after the next start`:tr`Usage shows after the controller’s next start`;
  if(contextPercent(live)==null)return tr`No reading yet`+" · "+ago(live.at);
  const line=`<meter min="0" max="${live.size}" value="${Math.min(live.used,live.size)}"></meter>${tr`${kilo(live.used)} / ${kilo(live.size)} used`}`;
  // A chat that rests keeps its size. Only while it works does a number that stands still say too little.
  return live.busy?reading(live,line+" · "+ago(live.at)):`<span ${aged(live.at)}>${line}</span>`;
}
export async function contextsPage(toast=()=>{}){
  const root=document.createElement("div");
  root.className="contexts-page";
  function draw(data){
    root.innerHTML=("<p>"+tr`This is how long a chat may get before older content is compacted. A larger size remembers more, but every turn uses more quota.`+"</p>"+table.filter(t=>!t.ai).map(target=>`<section class="card stack"><h2>${esc(target.title)}</h2>
        <p class="context-live">${usage(data.live[target.id],target)}</p>
        ${data.items.filter(r=>r.space===target.id).map(r=>`<label class="row"><span>${duty(target,r.role)} · ${providers[r.provider]}</span>
          <select data-key="${esc([r.space,r.role,r.provider].join("/"))}" aria-label="${tr`${esc(target.title)} ${duty(target,r.role)} ${providers[r.provider]} context`}">${choices(r)}</select></label>`).join("")}
      </section>`).join("")+'<p class="meta">'+tr`${esc(table.filter(t=>t.id!=="host"&&!t.ai).map(t=>t.title).join(tr`, `))} switch to the new size when idle, and the chat is kept. ${esc(table[0].name)} switches at its next start. Workers and reviewers use it from the next new session. The size for Gemini is set by Antigravity and cannot be changed here.`+'</p>\n       <p class="meta">'+tr`In a terminal: `+"<code>bin/hub context "+esc(table[1]?.id||"host")+" manager claude 750k</code>"+tr`, or `+" <code>default</code> "+tr`for the default.`+"</p>");
  }
  draw(await api("contexts"));
  root.onchange=async e=>{
    const box=e.target.closest("select[data-key]");
    if(!box)return;
    const [space,role,provider]=box.dataset.key.split("/"),size=Number(box.value);
    const base=[...box.options].find(o=>o.textContent.endsWith(tr`Default`));
    // Each reply replaces all rows. Keep two saves from repainting them in reverse order.
    const controls=root.querySelectorAll("select");
    for(const control of controls)control.disabled=true;
    try{
      draw(await api("contexts","POST",{space,role,provider,size:base===box.selectedOptions[0]?null:size}));
      toast(tr`Saved`);
    }catch(error){
      toast(error.message);
      // What was not saved must not look chosen.
      await api("contexts").then(draw,()=>{box.value=[...box.options].find(o=>o.defaultSelected).value;});
    }finally{for(const control of controls)control.disabled=false;}
  };
  return root;
}
