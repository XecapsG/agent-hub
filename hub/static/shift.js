// Who is on duty in a chat: Claude as usual, or Codex because the owner asked for it.
import {english,formats,say,tr} from "./lang.js";
import {ago,answer,esc,reading} from "./ui.js";

const names={claude:"Claude",codex:"Codex"};
const stages={asked:0,on:1,ending:2};
// The name belongs to the seat. Where the duty can change, the AI that wrote a message stands beside it.
export const writer=(by,seat,offered)=>by==="hub"?tr`System note`:by==="codex"?seat+" · "+tr`Codex standing in`:offered&&names[by]?seat+" · "+names[by]:seat;

async function ask(target,op,number){
  return answer(fetch("/controller/shift",{method:"POST",mode:"same-origin",redirect:"error",cache:"no-store",
    headers:{"X-Hub":"1","Content-Type":"application/json"},body:JSON.stringify({target,op,...(op==="form"?{}:{number})})}),tr`No connection. Please try again.`);
}
const clock=formats.day;
const until=at=>at?tr`, resets on ${clock.format(at*1000)}`:"";
function why(s){
  if(s.kind==="login")return tr`Claude sign-in is no longer valid`;
  if(s.kind==="quota")return tr`Claude says its quota is used up${until(s.reset)}`;
  return tr`Claude has only ${s.left}% of its quota left (${say(s.window)}${until(s.reset)})`;
}
// What is shown, and what one tap does, for each step of a change.
function words({holder,state,suggest,since}){
  const start=since?" · "+tr`since ${clock.format(since*1000)}`:"";
  if(holder==="codex"){
    if(state==="asked")return [tr`Handing over to Codex…`,tr`Stay with Claude`,"claude"];
    if(state==="ending")return [tr`Codex is writing its handover note…`+start,tr`Switch now, do not wait`,"claude"];
    return [tr`Codex is standing in`+start+" · "+tr`only prepares changes, never merges or deploys`,tr`Bring Claude back`,"claude"];
  }
  // With little left Claude still works, so that is only said. Being turned away is what stands out.
  const claude=tr`Claude is on duty`+start;
  const now=suggest?.kind==="low"?`${claude} · ${tr`${suggest.left}% of quota left. Codex can stand in when it runs out`}`:suggest?tr`${why(suggest)}. Codex can stand in`:claude;
  return [state==="asked"?tr`Handing back to Claude…`:now,tr`Ask Codex to stand in`,"codex"];
}

// One line over the input of a chat where the duty can change. It stays when no controller answers.
export function dutyLine(target,before,report,changed,named){
  const el=document.createElement("div");
  let shown=null;
  el.className="duty";
  el.hidden=true;
  el.innerHTML='<i aria-hidden="true"></i><span role="status"></span><button type="button"></button>';
  before.before(el);
  const [,label,button]=el.children;
  function show(duty){
    if(!duty)return;
    // A status poll started before a tap can arrive after its reply.
    if(shown&&(duty.number<shown.number||duty.number===shown.number&&stages[duty.state]<stages[shown.state]))return;
    const moved=shown&&shown.holder!==duty.holder,first=duty.offered&&!shown?.offered;
    shown=duty;
    el.hidden=!duty.offered;
    el.dataset.holder=duty.holder;
    el.classList.toggle("suggest",!!duty.suggest&&duty.suggest.kind!=="low");
    const [text,act]=words(duty);
    if(label.textContent!==text)label.textContent=text;
    button.textContent=act;
    if(first)named?.();
    if(moved)changed();
  }
  button.onclick=async()=>{
    if(words(shown)[2]==="codex"){
      document.dispatchEvent(new CustomEvent("duty",{detail:{target,done:show}}));
      return;
    }
    button.disabled=true;
    try{show(await ask(target,shown.state==="ending"?"finish":"claude",shown.number));}
    catch(err){report(err.message);}
    finally{button.disabled=false;}
  };
  show.offered=()=>!!shown?.offered;
  return show;
}

const share=q=>q?tr`${reading(q,esc(q.left)+"%")} left (${esc(say(q.window))}${esc(until(q.reset))}) · ${ago(q.at)}`:tr`no reading`;
// What the owner should know before the tap: what Codex gets, what stops, and what it may not do.
export async function shiftDialog({target,done},{modal,sheet,panel,toast,guarded}){
  modal(tr`Ask Codex to stand in`,"<small>"+tr`Checking…`+"</small>");
  const loading=panel.firstChild;
  const current=()=>sheet.open&&panel.firstChild===loading;
  const info=await ask(target,"form").catch(error=>{
    if(!current())return;
    panel.replaceChildren();
    throw error;
  });
  if(!current())return;
  if(info.holder==="codex"||info.offered===false){
    sheet.close();
    done(info);
    return;
  }
  const ready=info.login==="ready";
  modal(tr`Ask Codex to stand in`,`<div class="stack shift-form">
    ${info.suggest?`<p>${tr`${esc(why(info.suggest))}.`}</p>`:""}
    <p>${tr`When you press the button below, Claude stops in this chat right away and Codex takes over. It gets the history, unanswered messages and the brief.`}</p>
    <dl>
      <dt>${tr`Brief`}</dt><dd>${info.brief?ago(info.brief):tr`None yet. Codex will read the latest messages and the project files`}</dd>
      <dt>${tr`Codex quota`}</dt><dd>${share(info.codex)}</dd>
      <dt>${tr`Codex sign-in`}</dt><dd${ready?"":' class="warn"'}>${esc(say(info.signedIn))}</dd>
      <dt>${tr`Claude quota`}</dt><dd>${share(info.claude)}</dd>
      <dt>${tr`Will stop`}</dt><dd>${tr`${info.stops.length?tr`Claude’s helpers: ${info.stops.map(esc).join(tr`, `)}, and its`:english?"Claude’s":"Claude "} commands running in the background`}</dd>
    </dl>
    <p>${tr`Codex can only change its own copy. It cannot merge, deploy, delete, publish or spend money. You can press “Bring Claude back” at any time.`}</p>
    ${info.window?("<p>"+tr`While Codex stands in, this chat is offline in the Claude app. Please talk on this page. The app picks up again afterwards.`+"</p>"):""}
    ${info.online?"":("<p>"+tr`The controller is not running right now. The change is noted, and Codex takes over when it starts, usually within a minute.`+"</p>")}
    ${ready?"":('<p class="warn">'+tr`Codex has not confirmed that it is signed in, so it may not be able to take over. If it cannot, the chat goes back to Claude by itself.`+"</p>")}
    <button type="button" class="primary">${tr`Ask Codex to stand in`}</button></div>`);
  const button=panel.querySelector(".shift-form .primary");
  button.onclick=guarded(async()=>{
    done(await ask(target,"codex",info.number));
    if(button.isConnected)sheet.close();
    toast(tr`Noted. Handing over to Codex.`);
  });
}
