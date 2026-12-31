// The chats that a project runs itself: the owner takes one out of the left list, or puts it back. The left list and the window for the
// agents of a project use the same question and the same rows. controller/bridge.py keeps who closed a chat.
import {many,tr} from "./lang.js";
import {ago,answer,patience} from "./ui.js";
import {toRead} from "./shown.js";
import {targets} from "./targets.js";

const ask=(target,op)=>answer(fetch("/controller/chats",{method:"POST",mode:"same-origin",redirect:"error",cache:"no-store",signal:patience(),
  headers:{"Content-Type":"application/json","X-Hub":"1"},body:JSON.stringify({target,op})}),op==="look"?undefined:tr`Not confirmed. The list may be unchanged. Refresh the page to check.`);
// Everything that shows these chats hears of it at once, see ultra.js, overview.js and own-staff.js.
async function change(id,op){
  const now=await ask(id,op);
  document.dispatchEvent(new CustomEvent("chats",{detail:{...now,op}}));
}
export const bringBack=id=>change(id,"back");
const titled=space=>targets.find(t=>t.id===space)?.title||"";
const running=project=>tr`Its program still runs. The controller of ${project} stops it.`;
// Asked once, in the place of what was tapped. `name` is markup. True when the chat is gone, false when the owner keeps it.
export async function askRemoval(box,{id,name,space}){
  const now=await ask(id,"look"),project=titled(space);
  const more=[now.waiting&&tr`${now.waiting} of your messages ${many(now.waiting,"has","have")} no answer yet. It gets ${many(now.waiting,"it","them")} again once you put it back.`,now.asks&&tr`${now.asks} ${many(now.asks,"question","questions")} from it ${many(now.asks,"waits","wait")} for you and will be put away with it.`,
    now.link==="busy"?tr`It is working now. The Hub does not stop its program, the controller of ${project} does.`:now.link==="idle"&&running(project)].filter(Boolean);
  box.innerHTML=`<div class="chat-leave" role="group"><b>${tr`Remove “${name}” from the left?`}</b>${more.map(text=>`<p>${text}</p>`).join("")}
    <p>${tr`The conversation is kept. To put it back, open “Removed” and choose “Put back”.`}</p>
    <div class="row"><button type="button" class="soft" data-stay>${tr`Keep it`}</button><button type="button" class="primary" data-leave>${tr`Remove`}</button></div><small role="status"></small></div>`;
  const [stay,leave]=box.querySelectorAll("button");
  stay.focus({preventScroll:true});
  box.scrollIntoView?.({block:"nearest"});
  return new Promise(done=>{
    stay.onclick=()=>done(false);
    leave.onclick=async()=>{
      stay.disabled=leave.disabled=true;
      try{await change(id,"remove");done(true);}
      catch(err){stay.disabled=leave.disabled=false;box.querySelector("[role=status]").textContent=err.message;}
    };
  });
}
export const removedTitle=n=>tr`Removed: ${n}`;
// `data-chat-back` is heard by ultra.js, wherever it stands.
export const removedRows=(chats,space)=>chats.map(c=>`<div class="chat-out"><b>${toRead(c.name,space)}</b><small>${tr`removed ${ago(c.at)}`}</small>${
  c.runs?`<small class="chat-runs">${running(titled(space))}</small>`:""}<button type="button" class="soft" data-chat-back="${c.id}">${tr`Put back`}</button></div>`).join("");
