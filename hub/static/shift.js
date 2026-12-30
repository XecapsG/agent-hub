// The owner chooses a controller for each chat. Access is set separately for each project.
import {english,formats,say,tr} from "./lang.js";
import {ago,answer,esc,reading} from "./ui.js";

const names={claude:"Claude",codex:"Codex"};
const stages={asked:0,on:1,ending:2,blocked:3};
// The name belongs to the seat. Where the duty can change, the AI that wrote a message stands beside it.
export const writer=(by,seat,offered)=>by==="hub"?tr`System note`:(offered||by==="codex")&&names[by]?seat+" · "+names[by]:seat;
const scope=({full})=>full?tr`Full access`:tr`Current permissions not verified yet`;

async function ask(target,op,number,keys){
  return answer(fetch("/controller/shift",{method:"POST",mode:"same-origin",redirect:"error",cache:"no-store",
    headers:{"X-Hub":"1","Content-Type":"application/json"},body:JSON.stringify({target,op,...(op==="form"?{}:{number}),...(keys?.length?{keys}:{})})}),tr`Connection failed. Result unknown. Check the chat.`);
}
const clock=formats.day;
const until=at=>at?tr`, resets on ${clock.format(at*1000)}`:"";
function why(s,name="Claude"){
  if(s.kind==="login")return tr`Sign-in expired. Usage not updated. Sign in again.`;
  if(s.kind==="quota")return tr`${name} says its quota is used up${until(s.reset)}`;
  // What only this chat has seen: its controller does not answer. The time is its last sign of life.
  if(s.kind==="missing")return tr`The program of ${name} is not on this server`;
  if(s.kind==="low")return tr`${name} has only ${s.left}% of its quota left (${say(s.window)}${until(s.reset)})`;
  const since=formats[Date.now()/1000-s.since<72000?"time":"day"].format(s.since*1000);
  if(s.kind==="silent")return tr`${name} has not answered since ${since}`;
  if(s.kind==="down")return tr`The service of ${name} has not worked since ${since}`;
  return tr`The program of ${name} has kept stopping since ${since}`;
}
// What is shown, and what one tap does, for each step of a change.
function words(duty){
  const {holder,state,suggest,since,full}=duty;
  const start=since?" · "+tr`since ${clock.format(since*1000)}`:"";
  const name=tr`Controller`+" · "+names[holder];
  if(duty.needsRestart)return [tr`The controller is out of date. Restart this chat with the new version before switching.`,"",""];
  if(holder==="codex"){
    if(state==="blocked")return [tr`Codex is paused. Messages are saved. Switch to Claude.`,tr`Switch to Claude`,"claude"];
    if(state==="asked")return [tr`Switching to Codex…`,tr`Cancel and keep Claude`,"claude"];
    if(state==="ending")return [tr`Codex is writing the handover…`+start,tr`Switch to Claude now`,"claude"];
    return [name+" · "+scope(duty)+(full?"":start)+(suggest?" · "+why(suggest,"Codex"):""),tr`Switch to Claude`,"claude"];
  }
  const now=name+start+(suggest?" · "+why(suggest):"");
  return [state==="asked"?tr`Switching to Claude…`:now,tr`Switch to Codex`,"codex"];
}

// A full controller's switch action lives in the avatar menu.
// Show the separate row for transitions, restricted roles and quota notices.
export function dutyLine(target,before,report,changed,named){
  const el=document.createElement("div");
  let shown=null;
  el.className="duty";
  el.hidden=true;
  el.innerHTML='<i aria-hidden="true"></i><span role="status"></span><button type="button"></button>';
  before.before(el);
  const [,label,button]=el.children,choices=before.querySelector?.(".choices");
  function show(duty){
    if(!duty||!Object.hasOwn(names,duty.holder)||!Object.hasOwn(stages,duty.state))return;
    // A status poll started before a tap can arrive after its reply.
    if(shown&&(duty.number<shown.number||duty.number===shown.number&&stages[duty.state]<stages[shown.state]))return;
    const moved=shown&&shown.holder!==duty.holder,first=duty.offered&&(!shown?.offered||shown.full!==duty.full);
    shown=duty;
    if(choices){
      const compact=duty.holder==="codex"&&duty.full&&duty.state==="on"&&duty.online!==false&&!duty.suggest;
      if(compact&&el.parentNode!==choices)choices.append(el);
      else if(!compact&&el.parentNode===choices)before.before(el);
    }
    el.hidden=!duty.offered&&!duty.needsRestart;
    button.hidden=!duty.offered;
    el.dataset.holder=duty.holder;
    el.classList.toggle("suggest",!!duty.suggest&&duty.suggest.kind!=="low");
    const [status,act]=words(duty);
    const text=duty.offered&&duty.online===false&&!duty.suggest?tr`The controller is offline. Start this chat to use the saved choice.`:status;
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
  show.full=()=>!!shown?.full;
  return show;
}

// The line above every page for the other chats whose controller cannot answer. One sentence for each reason, one button for each chat.
export function awayLine(box,rows,named,done){
  const groups=new Map();
  for(const {id,duty} of rows){
    const text=why(duty.suggest,names[duty.holder]);
    groups.set(text,[...(groups.get(text)||[]),{id,duty}]);
  }
  const wanted=JSON.stringify([...groups].map(([text,list])=>[text,list.map(({id,duty})=>[id,duty.number])]));
  if(box.dataset.rows===wanted)return;
  box.dataset.rows=wanted;
  box.hidden=!groups.size;
  box.replaceChildren(...[...groups].map(([text,list])=>{
    const line=document.createElement("p"),said=document.createElement("span");
    said.textContent=text;
    line.append(said,...list.map(({id,duty})=>{
      const button=document.createElement("button"),to=duty.holder==="claude"?"codex":"claude";
      button.type="button";
      button.textContent=tr`${named(id)}: switch to ${names[to]}`;
      button.onclick=()=>{
        if(to==="codex"){document.dispatchEvent(new CustomEvent("duty",{detail:{target:id,done}}));return;}
        button.disabled=true;
        ask(id,to,duty.number).then(done,err=>{button.disabled=false;said.textContent=err.message;});
      };
      return button;
    }));
    return line;
  }));
}

const share=q=>q?tr`${reading(q,esc(q.left)+"%")} left (${esc(say(q.window))}${esc(until(q.reset))}) · ${ago(q.at)}`:tr`no reading`;
// What the owner should know before the tap: what Codex gets, what stops, and what it may not do.
export async function shiftDialog({target,done},{modal,sheet,panel,toast,guarded}){
  const title=tr`Switch to Codex`;
  modal(title,"<small>"+tr`Checking…`+"</small>");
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
  modal(title,`<div class="stack shift-form">
    ${info.suggest?`<p>${tr`${esc(why(info.suggest))}.`}</p>`:""}
    <p>${tr`Once you confirm, Claude stops work in this chat immediately. Codex becomes the controller and receives the history, unanswered messages and brief.`}</p>
    <dl>
      <dt>${tr`Codex access`}</dt><dd>${scope(info)}</dd>
      <dt>${tr`Brief`}</dt><dd>${info.brief?ago(info.brief):tr`None yet. Codex will read the latest messages and the project files`}</dd>
      <dt>${tr`Codex quota`}</dt><dd>${share(info.codex)}</dd>
      <dt>${tr`Codex sign-in`}</dt><dd${ready?"":' class="warn"'}>${esc(say(info.signedIn))}</dd>
      <dt>${tr`Claude quota`}</dt><dd>${share(info.claude)}</dd>
      <dt>${tr`Will stop`}</dt><dd>${tr`${info.stops.length?tr`Claude’s helpers: ${info.stops.map(esc).join(tr`, `)}, and its`:english?"Claude’s":"Claude "} commands running in the background`}</dd>
    </dl>
    <p>${tr`Codex can edit the project directly, commit, deploy, use the network and start programs. You can switch to Claude at any time.`}</p>
    <p><a href="#settings/locks/${esc(target)}">${tr`See what stays closed to Codex here`}</a></p>
    ${info.window?("<p>"+tr`While Codex is the controller, use this page. This chat goes offline in the Claude app until you switch to Claude.`+"</p>"):""}
    ${info.online?"":("<p>"+tr`The controller is offline. Start this chat to use the saved choice.`+"</p>")}
    ${ready?"":('<p class="warn">'+tr`Sign-in unconfirmed. The current controller stays if the switch fails. Check the target account.`+"</p>")}
    ${info.keys?.length?`<fieldset class="keys"><legend>${tr`Keys and sign-in files`}</legend>
      <p>${tr`Sharing is off by default. Codex can read only the sign-in files and keys you select for this switch. Their contents go to OpenAI and cannot be recalled. Switching to Claude ends that access. Use a separate key with minimal permissions and replace it afterwards.`}</p>
      ${info.keys.map(k=>`<label><input type="checkbox" value="${esc(k)}"><span>${esc(k)}</span></label>`).join("")}</fieldset>`:""}
    <button type="button" class="primary">${title}</button></div>`);
  const button=panel.querySelector(".shift-form .primary");
  button.onclick=guarded(async()=>{
    const saved=await ask(target,"codex",info.number,[...panel.querySelectorAll(".keys input")].filter(box=>box.checked).map(box=>box.value));
    done(saved);
    if(button.isConnected)sheet.close();
    toast(saved.online===false?tr`The controller is offline. Start this chat to use the saved choice.`:tr`Saved. Switching to Codex.`);
  });
}
