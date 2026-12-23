import {many,say,tr} from "./lang.js";
import {explainTerms} from "./ui.js";
// Only structured provider events produce a decision. Message text is inert.
const byStudio=new Map();
const openButton=document.querySelector("#attention");
const dialog=document.querySelector("#decisions");
const list=document.querySelector("#requests");
const labels={command:tr`Wants to run a command`,network:tr`Wants to go online`,input:tr`Needs an answer`,draft:tr`Suggested answers`,native:tr`Look at it in Codex`,
  owner:tr`Only you can do this`,blocked:tr`Repeated request paused`};
function node(tag,text){
  const el=document.createElement(tag);
  el.textContent=text;
  return el;
}
function button(text,fn){
  const b=node("button",text);
  b.type="button";
  b.onclick=fn;
  return b;
}
function needsDecision(item){
  return item.card.kind!=="blocked" && (!item.busy || item.uncertain);
}
export function decisionCounts(){
  const counts={};
  for(const [id,{groups}] of byStudio){
    counts[id]=[...groups.values()].filter(g=>[...g.members.values()].some(needsDecision)).length;
  }
  return counts;
}
function counts(){
  let total=0, pending=0;
  const live=decisionCounts();
  for(const [id,{entries}] of byStudio){
    const tag=document.querySelector('[data-count="'+id+'"]');
    const count=live[id];
    if(tag){
      tag.hidden=!entries.size;
      tag.textContent=count?tr`${count} open`:tr`See status`;
    }
    total+=entries.size;
    pending+=count;
  }
  openButton.hidden=!total;
  openButton.textContent=pending?tr`Waiting for you`+" · "+pending:tr`Requests`;
  openButton.classList.toggle("status-only",pending===0);
  if(!total && dialog.open)dialog.close();
  document.dispatchEvent?.(new Event("workstatus"));
}
openButton.onclick=()=>dialog.showModal();
document.querySelector("#close-decisions").onclick=()=>dialog.close();

// Only group when the server has verified a shared scope. Old gateways send no group.
function groupKey(card){
  if(typeof card.group!=="string" || !card.group || !["command","network","input","blocked","owner","native"].includes(card.kind)){
    return JSON.stringify([card.key]);
  }
  return JSON.stringify([card.group,card.kind==="owner",card.cwd,card.command,card.reason]);
}
function makeGroup(name,card){
  const box=node("article",""), heading=node("h3",""), count=node("small",""), notices=node("div","");
  const members=new Map();
  box.className="card decision";
  box.append(heading,count);
  if(card.reason)box.append(node("p",card.reason));
  const terms=explainTerms([card.reason,card.title,...(card.questions||[]).map(q=>q.title)].join(" "));
  if(terms)box.append(terms);
  if(card.command)box.append(node("pre",[card.cwd,card.command].filter(Boolean).join("\n")));
  notices.className="decision-notices";
  box.append(notices);
  list.append(box);

  function render(){
    const all=[...members.values()], active=all.filter(item=>item.row);
    const kind=(all.find(needsDecision)||active[0]||all[0]).card.kind;
    heading.textContent=name+" · "+labels[kind];
    const blocked=all.filter(item=>item.card.kind==="blocked").length;
    count.hidden=all.length===1 && !blocked;
    count.textContent=blocked?tr`${blocked} repeated ${many(blocked,"reminder","reminders")} held back. No need to send again.`:
      tr`${all.length} in this group. Please check each one.`;
    const lines=new Set();
    for(const {card,row} of all){
      if(row || card.kind==="blocked")continue;
      lines.add(say(card.title));
      if(card.impact)lines.add(say(card.impact));
    }
    if(kind==="owner")lines.add(tr`First check the reason, the effect and the steps. Administrator work is yours to do. An assistant cannot do it for you.`);
    if(blocked===all.length)lines.add(tr`The repeated request is paused. If the task is still waiting, check its progress in the original chat.`);
    notices.replaceChildren(...[...lines].map(text=>node("p",text)));
    notices.hidden=!lines.size;
  }
  return {members,render,box,sequence:0};
}

export function decisions(id,name,post,fill){
  const entries=new Map(), groups=new Map();
  byStudio.set(id,{entries,groups});
  function remove(key,replacing=false){
    const item=entries.get(key);
    if(!item)return;
    const {group,card}=item;
    item.row?.remove();
    entries.delete(key);
    group.members.delete(key);
    if(group.members.size)group.render();
    else{
      group.box.remove();
      groups.delete(groupKey(card));
    }
    if(!replacing)counts();
  }
  function reset(){
    for(const group of groups.values())group.box.remove();
    entries.clear();
    groups.clear();
    counts();
  }
  function add(card){
    if(entries.has(card.key))return;
    const key=groupKey(card);
    const group=groups.get(key)||makeGroup(name,card);
    groups.set(key,group);
    const item={card,group};
    entries.set(card.key,item);
    group.members.set(card.key,item);
    if(["command","network","input","draft"].includes(card.kind))addControls(item);
    group.render();
    counts();
  }
  function addControls(item){
    const {group,card}=item;
    // Never reassign an existing button to a different request after resolution.
    const num=++group.sequence;
    const row=item.row=node("details",""), summary=node("summary",tr`Request ${num}`);
    const box=node("div","");
    row.className="decision-item";
    box.className="stack";
    row.open=num===1;
    summary.hidden=num===1;
    const earlier=group.box.querySelector(".decision-item summary");
    if(earlier)earlier.hidden=false;
    row.append(summary,box);
    group.box.append(row);
    const result=item.result=node("p","");
    result.setAttribute("role","status");
    const current=()=>entries.get(card.key)===item && box.isConnected;
    async function submit(value){
      if(!current() || item.busy)return;
      item.busy=true;
      counts();
      box.querySelectorAll("button,input,select").forEach(x=>x.disabled=true);
      result.textContent=tr`Sending…`;
      try{
        const res=await post("answer",{key:card.key,value});
        if(!current() || item.acknowledged)return;
        if(res.ok){
          result.textContent=tr`Sent to the workbench. Waiting for the controller to confirm.`;
          return;
        }
        result.textContent=tr`The request expired or the connection dropped. Please check in the chat it came from.`;
      }catch{
        if(!current() || item.acknowledged)return;
        result.textContent=tr`The result is unknown. Check in the chat it came from, so it is not sent twice.`;
      }
      item.uncertain=true;
      counts();
    }
    box.append(node("p",say(card.title)));
    if(card.impact)box.append(node("p",say(card.impact)));
    if(card.kind==="command")box.append(node("small",tr`Allows only the command above, once. If you deny it, this step does not run.`));
    if(card.kind==="network")box.append(node("small",tr`If you allow this, the current task can go online several times. If you deny it, this request is turned down.`));
    const actions=document.createElement("div");
    actions.className="row";
    if(["command","network"].includes(card.kind)){
      actions.append(button(tr`Deny`,()=>submit("decline")),
        button(card.kind==="command"?tr`Allow once`:tr`Allow network for this turn`,()=>submit("accept")));
    }else if(card.questions){
      const fields=card.questions.map(q=>{
        const label=node("label",q.title), pick=document.createElement("select");
        pick.append(new Option(tr`Please choose`,""));
        q.options.forEach((o,i)=>pick.append(new Option(o.label+(o.description?" · "+o.description:""),String(i))));
        const other=document.createElement("input");
        other.placeholder=tr`Type an answer`;
        other.maxLength=500;
        if(q.options.length)label.append(pick);
        if(q.free)label.append(other);
        box.append(label);
        return ()=>q.free && other.value.trim()?other.value.trim():pick.value===""?null:Number(pick.value);
      });
      const draft=card.kind==="draft";
      actions.append(button(draft?tr`Put into this controller’s draft`:tr`Send choices`,()=>{
        if(!current())return;
        const values=fields.map(fn=>fn());
        if(values.includes(null)){result.textContent=tr`Please answer every question first.`;return;}
        if(!draft)return submit(values);
        const response=values.map((v,i)=>card.questions[i].title+" "+(typeof v==="number"?card.questions[i].options[v].label:v)).join("\n");
        if(!fill(response)){result.textContent=tr`Finish dictating first, and check that the draft is not too long.`;return;}
        dialog.close();
        remove(card.key);
      }));
    }
    box.append(actions,result);
  }
  function update(data){
    if(data.state==="idle"){reset();return;}
    if(data.needsInput===false || data.waitingForOwner===false)remove("waiting");
    if(data.request){remove("waiting",true);add(data.request);}
    if(data.resolved){remove(data.resolved);remove("waiting");}
    const ack=entries.get(data.submitted);
    if(ack?.busy){
      ack.acknowledged=true;
      ack.uncertain=false;
      counts();
      ack.result.textContent=tr`Handed to the controller. Waiting for the system.`;
    }
    if(data.message?.role==="owner" || data.catchup?.some(m=>m.role==="owner") ||
       (Array.isArray(data.questionDrafts) && !data.questionDrafts.length))remove("draft");
    const matchingInput=questions=>[...entries.values()].find(({card})=>
      (card.kind==="input" || card.kind==="blocked") && card.questions &&
      JSON.stringify(card.questions)===JSON.stringify(questions));
    const draft=entries.get("draft");
    const live=draft && matchingInput(draft.card.questions);
    if(live){
      // Keep an unfinished selection, but require a fresh click for the actual question.
      if(live.row && !live.busy){
        const fields=live.row.querySelectorAll("select,input");
        draft.row.querySelectorAll("select,input").forEach((field,i)=>fields[i].value=field.value);
      }
      remove("draft");
    }
    if(data.questionDrafts?.length && !matchingInput(data.questionDrafts) &&
       JSON.stringify(entries.get("draft")?.card.questions)!==JSON.stringify(data.questionDrafts)){
      remove("draft",true);
      add({kind:"draft",key:"draft",title:tr`Your choices go into the draft. Check it before you send.`,questions:data.questionDrafts});
    }
    if((data.needsInput || data.waitingForOwner) && !entries.size){
      add({kind:"native",key:"waiting",title:tr`The workbench cannot see the details. Open this controller’s chat in the Codex app.`});
    }
  }
  return {update,reset};
}
