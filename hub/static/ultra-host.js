import {tr} from "./lang.js";
import {api} from "./ui.js";
import {server,requests,wireRequests,projects,storage,archiveCard} from "./views.js";
import {planEditor,planList} from "./plan.js";
import {accountsPage} from "./accounts.js";
import {reportedSizes} from "./rules.js";
import {usagePage} from "./usage.js";
import {contextsPage} from "./contexts.js";
import {loadPanel} from "./load.js";
import {reposPage,wireRepos} from "./repos.js";
import {filesPage} from "./files.js";
import {mcpPage} from "./mcp.js";

// Reuse the actual plan editor, resource forms, history and checks in this document.
export async function hostView(key,id,reload,toast,propose){
  const root=document.createElement("div");
  root.className="workspace host";
  let page;
  if(key==="usage"){
    // Whole-hour zones need only the smaller hourly totals.
    const headers=new Date().getTimezoneOffset()%60?{}:{"X-Short":"1"};
    root.append(usagePage(await api("usage","GET",null,headers),reload));
  }
  else if(key==="contexts")root.append(await contextsPage(toast),reportedSizes());
  else if(key==="accounts")root.append(await accountsPage());
  else if(key==="git"){
    root.innerHTML=reposPage(await api("git"));
    wireRepos(root,api);
  }
  else if(key==="files")root.append(await filesPage(id,toast));
  else if(key==="mcp")root.append(await mcpPage(id));
  else{
    const readArchive=key==="storage"&&!document.hidden;
    const data=await api("ultra/host/dashboard","GET",null,readArchive?{"X-Storage":"1"}:{});
    if(key==="plan"){
      if(id && !/^[1-9][0-9]{0,17}$/.test(id))throw new Error(tr`Invalid plan number. Nothing opened. Choose from the plan list.`);
      page=id?planEditor(await api("plans/"+id),data,toast):planList(data,toast);
    }
    if(key==="server")page={html:server(data)};
    if(key==="storage"){
      root.innerHTML=storage(data);
      // A missing field means this installation has no reader. A null report can appear later.
      if(!readArchive||"archive" in data){
        const box=root.querySelector("[data-archive]");
        let seen=JSON.stringify(data.archive);
        root.updateArchive=archive=>{
          if(!root.isConnected||document.hidden)return;
          if(archive===undefined)delete root.updateArchive;
          const next=JSON.stringify(archive);
          if(seen===next)return;
          box.innerHTML=archiveCard(archive);
          seen=next;
        };
      }
    }
    if(key==="projects")page=projects(data,decodeURIComponent(id||""));
    if(key==="requests")page={html:requests(data),wire:()=>wireRequests(reload)};
    if(page)root.innerHTML=page.html;
    if(key==="server"&&!data.lacks?.numbers)root.prepend(await loadPanel(propose));
  }
  return {root,wire:page?.wire,editor:page?.flush?page:null};
}
