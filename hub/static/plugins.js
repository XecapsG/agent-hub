// What counts for every device: may the Hub translate the owner's words, and the answers? hub/plugins.py has the table and keeps the choice.
import {english,many,number,tr} from "./lang.js";
import {answer,api,esc} from "./ui.js";

const cents=n=>n>0&&n<.01?tr`less than $0.01`:"$"+n.toFixed(2);

// What somebody should know before the switch, line by line.
function facts(p){
  const flash=p.translationConnection==="own";
  return [flash?(p.deepseek?tr`The translator uses only DeepSeek V4.1 Flash. If it fails, the original stays visible and you can retry.`:
      tr`Translator offline. Original kept. Check the key for translation.`):p.deepseek?tr`DeepSeek translates, so the texts go to DeepSeek. When it does not answer, what you say goes to Claude instead.`:
      tr`There is no DeepSeek key here, so Claude translates everything. The texts go to Claude and count in its quota. For DeepSeek enter a key with bin/hub setup deepseek in a terminal on the server.`,
    p.claude_only.length&&!flash?tr`Only Claude reads these, never DeepSeek: ${p.claude_only.map(esc).join(tr`, `)}.`:"",
    (p.as_is.length||flash&&p.claude_only.length)?tr`Never translated: ${[...p.as_is,...flash?p.claude_only:[]].map(esc).join(tr`, `)}.`:"",
    p.claude_only.length||p.as_is.length?"":tr`To keep a project away from DeepSeek, name it under claude_only in config/hub.json.`,
    tr`Last 24 hours: ${number.format(p.day.tokens)} ${many(number.format(p.day.tokens),"token","tokens")}, about ${cents(p.day.dollars)}. Showing the AIs' words in Chinese costs at most ${cents(p.limit)} in 24 hours. After that they stay in English for a while.`,
    p.english?"":tr`The AIs here are set to another language than English. While “The AIs write English, I read Chinese” is on they write English, each chat from its next start.`,
    english?tr`“The AIs write English, I read Chinese” only shows on the page in Chinese.`:""].filter(Boolean);
}
// `settle(word)` keeps what is being written, or says no. `again` loads the page once more, because it learns only then what is on.
export function pluginsPanel(settle,again){
  const box=document.createElement("section");
  box.id="plugins";
  box.innerHTML=`<small>${tr`Both count on every device.`}</small><small role="status"></small><div></div>`;
  const [list,status]=[box.querySelector("div"),box.querySelector("[role=status]")];
  const row=(part,on,name,about)=>`<label><input type="checkbox" data-part="${part}" ${on?"checked":""}>${name}<small>${about}</small></label>`;
  function draw({plugins}){
    list.innerHTML=plugins.map(p=>`<div class="pg-one" data-plugin="${esc(p.id)}">${row("prompts",p.parts.prompts,tr`Allow translation of my Chinese messages into English`,tr`Choose original or English in Settings or beside the input. Turning this off sends originals from all browsers.`)}
      ${row("shown",p.parts.shown,tr`The AIs write English, I read Chinese`,tr`Answers, questions, tasks and reports are shown in Chinese. One click shows the original.`)}
      <ul>${facts(p).map(line=>`<li>${line}</li>`).join("")}</ul></div>`).join("");
    for(const p of plugins){
      const fields=[...list.querySelectorAll(`[data-plugin="${p.id}"] input`)];
      for(const field of fields)field.onchange=async()=>{
        const parts={...p.parts,[field.dataset.part]:field.checked};
        for(const one of fields)one.disabled=true;
        status.textContent="";
        try{
          if(await settle(tr`Switch the plugin`)){
            await answer(fetch("/controller/plugins",{method:"POST",headers:{"Content-Type":"application/json","X-Hub":"1"},body:JSON.stringify({id:p.id,parts})}),tr`Action incomplete. Result unknown. Check the latest record.`);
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
