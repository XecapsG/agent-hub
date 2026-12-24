// The part Plugins of the host's settings: what is off until the owner switches it on. hub/plugins.py has the table and keeps the choice.
import {english,many,number,say,tr} from "./lang.js";
import {answer,api,esc} from "./ui.js";

const cents=n=>n>0&&n<.01?tr`less than $0.01`:"$"+n.toFixed(2);

// What somebody should know before the switch, line by line.
function facts(p){
  return [p.deepseek?tr`DeepSeek translates, so the texts go to DeepSeek. When it does not answer, what you say goes to Claude instead.`:
      tr`There is no DeepSeek key here, so Claude translates everything. The texts go to Claude and count in its quota. For DeepSeek enter a key with bin/hub setup deepseek in a terminal on the server.`,
    p.claude_only.length?tr`Only Claude reads these, never DeepSeek: ${p.claude_only.map(esc).join(tr`, `)}.`:"",
    p.as_is.length?tr`Never translated: ${p.as_is.map(esc).join(tr`, `)}.`:"",
    p.claude_only.length||p.as_is.length?"":tr`To keep a project away from DeepSeek, name it under claude_only in config/hub.json.`,
    tr`Last 24 hours: ${number.format(p.day.tokens)} ${many(number.format(p.day.tokens),"token","tokens")}, about ${cents(p.day.dollars)}. Showing the AIs' words in Chinese costs at most ${cents(p.limit)} in 24 hours. After that they stay in English for a while.`,
    p.english?"":tr`The AIs here are set to another language than English. While “The AIs write English, I read Chinese” is on they write English, each chat from its next start.`,
    english?tr`“The AIs write English, I read Chinese” only shows on the page in Chinese.`:""].filter(Boolean);
}
// `settle(word)` keeps what is being written, or says no. `again` loads the page once more, because it learns only then what is on.
export function pluginsPanel(settle,again){
  const box=document.createElement("section");
  box.id="plugins";
  box.innerHTML=`<h2>${tr`Plugins`}</h2><small role="status"></small><div></div>`;
  const [list,status]=[box.querySelector("div"),box.querySelector("[role=status]")];
  const row=(part,on,name,about)=>`<label><input type="checkbox" data-part="${part}" ${on?"checked":""}>${name}<small>${about}</small></label>`;
  function draw({plugins}){
    list.innerHTML=plugins.map(p=>`<div class="pg-one" data-plugin="${esc(p.id)}">${row("all",p.parts.prompts||p.parts.shown,`<b>${esc(say(p.name))}</b>`,esc(say(p.about)))}
      <div class="pg-parts">${row("prompts",p.parts.prompts,tr`I speak Chinese, the AIs get English`,tr`What you say or type in Chinese is put into English before it goes out, and your own words stay with the message. A switch beside each field turns it off in this browser.`)}
      ${row("shown",p.parts.shown,tr`The AIs write English, I read Chinese`,tr`Answers, questions, tasks and reports are shown in Chinese. One click shows the original.`)}</div>
      <ul>${facts(p).map(line=>`<li>${line}</li>`).join("")}</ul></div>`).join("");
    for(const p of plugins){
      const fields=[...list.querySelectorAll(`[data-plugin="${p.id}"] input`)];
      for(const field of fields)field.onchange=async()=>{
        const part=field.dataset.part,parts=part==="all"?{prompts:field.checked,shown:field.checked}:{...p.parts,[part]:field.checked};
        for(const one of fields)one.disabled=true;
        status.textContent="";
        try{
          if(await settle(tr`Switch the plugin`)){
            await answer(fetch("/controller/plugins",{method:"POST",headers:{"Content-Type":"application/json","X-Hub":"1"},body:JSON.stringify({id:p.id,parts})}),tr`That did not work. Please try again.`);
            return again();
          }
        }catch(error){status.textContent=error.message;}
        draw({plugins});
      };
    }
  }
  api("plugins").then(draw).catch(error=>{status.textContent=error.message;});
  return box;
}
