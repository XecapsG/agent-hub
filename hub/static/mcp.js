// The page MCP tools: which MCP servers each project has. Names and kinds only. hub/mcp.py
import {many,tr} from "./lang.js";
import {api,esc,empty,ago} from "./ui.js";

const programs={claude:"Claude Code",codex:"Codex"};
const kinds={stdio:tr`Local program`,http:tr`network address`,sse:tr`network address`,ws:tr`network address`};
const live={connected:tr`Connected`,failed:tr`Connection failed. Status unknown. Check the network.`,"needs-auth":tr`Needs sign-in`,pending:tr`Connecting`,disabled:tr`Off`};

const server=row=>`<li><b>${esc(row.name)}</b><small>${kinds[row.kind]||tr`unknown kind`}</small></li>`;
const command=text=>`<div class="mc-command"><code>${esc(text)}</code><button type="button" class="soft" data-copy>${tr`Copy`}</button></div>`;
const told=row=>`<li><b>${esc(row.name)}</b><span class="pill" data-on="${row.state==="connected"?"on":"off"}">${live[row.state]||tr`Status unknown`}</span>
  ${row.tools.length?`<details><summary>${tr`${row.tools.length} ${many(row.tools.length,"tool","tools")}`}</summary><p>${row.tools.map(name=>`<code>${esc(name)}</code>`).join(" ")}</p></details>`:""}</li>`;
function project(p,at){
  if(p.private)return `<article class="card mc-card" data-space="${esc(p.space)}"><h3>${esc(p.title)}</h3><p class="meta">${tr`Claude-only project. Settings skipped.`}</p></article>`;
  const chats=p.running.map(chat=>`<section><h4>${tr`Last reported by ${chat.controller?tr`${esc(chat.title)} controller`:esc(chat.title)},`} ${ago(chat.at)}</h4>${chat.servers.length?`<ul>${chat.servers.map(told).join("")}</ul>`:`<p class="meta">${tr`No MCP servers here`}</p>`}</section>`).join("");
  return `<article class="card mc-card" data-space="${esc(p.space)}"><h3>${esc(p.title)}</h3>${chats}
    <section><h4>${tr`Project settings`} · .mcp.json</h4>${p.servers?.length?`<ul>${p.servers.map(server).join("")}</ul>`:`<p class="meta">${p.servers?tr`None`:at==null?tr`Reading…`:tr`File format unsupported. Nothing read. Check the format.`}</p>`}</section>
    <details class="mc-change"><summary>${tr`View or edit in terminal`}</summary>${Object.entries(p.commands).map(([key,rows])=>`<h4>${programs[key]}</h4>${rows.map(command).join("")}`).join("")}
      <p class="meta">${tr`Put your own words for NAME and PROGRAM. list starts the servers and prints their addresses in the terminal.`}</p></details></article>`;
}

export async function mcpPage(focus){
  const root=document.createElement("div");
  root.className="mc-page";
  let turn=0;
  async function load(n,first){
    for(let wait=500,drawn=false;;wait=Math.min(wait*1.5,4000)){
      const data=drawn||!first?await api("mcp"):first;
      if(n!==turn)return;
      if(!data.reading||!drawn){
        drawn=true;
        root.innerHTML=`<div class="fl-line"><span>${tr`Names and types only. Edit in terminal.`}</span><span class="fl-age">${data.at?ago(data.at):""}${data.reading?" · "+tr`Reading…`:""}</span><button type="button" class="soft" data-again>${tr`Read again`}</button></div>
          <details class="mc-codex"${root.querySelector(".mc-codex")?.open?" open":""}><summary>${tr`Why no Codex?`}</summary><p>${tr`Codex shows no list, because its settings file may hold keys and the Hub does not open it.`}</p></details>
          <div class="mc-grid">${data.projects.map(p=>project(p,data.at)).join("")}</div>
          <details class="mc-from"><summary>${tr`Where this comes from`}</summary><p>${tr`The Claude chats of the Hub report their servers and tools when an answer begins. They are noted every 5 minutes at most.`}</p>
          <p>${tr`Besides that only the .mcp.json of each project is read, and only names and kinds are kept. Settings files of people and programs stay closed, and so do transcripts.`}</p></details>`;
        if(focus)requestAnimationFrame(()=>{
          if(n!==turn||!root.isConnected)return;
          root.querySelector(`[data-space="${CSS.escape(focus)}"]`)?.scrollIntoView({block:"start"});
          focus="";
        });
      }
      if(!data.reading)return;
      await new Promise(done=>setTimeout(done,wait));
      if(n!==turn||!root.isConnected)return;
    }
  }
  function refresh(first){
    const n=++turn;
    load(n,first).catch(err=>{if(n===turn)root.innerHTML=empty(err.message);});
  }
  root.onclick=async e=>{
    const b=e.target.closest("button");
    if(!b)return;
    if("again" in b.dataset)refresh();
    if("copy" in b.dataset){
      try{await navigator.clipboard.writeText(b.previousElementSibling.textContent);b.textContent=tr`Copied`;}
      catch{b.textContent=tr`Copy failed. Original kept. Select the text to copy manually.`;}
    }
  };
  // Return the first cards before the poll checks whether the page is still open.
  refresh(await api("mcp"));
  return root;
}
