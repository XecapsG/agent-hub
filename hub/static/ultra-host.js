import {tr} from "./lang.js";
import {api,empty} from "./ui.js";
import {server,requests,wireRequests,projects,storage} from "./views.js";
import {planEditor,planList} from "./plan.js";
import {accountsPage} from "./accounts.js";
import {paintSessions,rulesPage} from "./rules.js";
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
  else if(key==="contexts")root.append(await contextsPage(toast));
  else if(key==="accounts")root.append(await accountsPage());
  else if(key==="git"){
    root.innerHTML=reposPage(await api("git"));
    wireRepos(root,api);
  }
  else if(key==="files")root.append(await filesPage(id,toast));
  else if(key==="mcp")root.append(await mcpPage(id));
  else if(key==="rules"){
    const data=await api("rules");
    for(const studio of data.studios)studio.url=null;
    root.append(rulesPage(data,reload,toast));
    if(id==="context")page={wire:()=>{paintSessions();root.querySelector("#controller-context")?.scrollIntoView({block:"start"});}};
  }else{
    const data=await api("ultra/host/dashboard");
    if(key==="plan"){
      if(id && !/^[1-9][0-9]{0,17}$/.test(id))throw new Error(tr`Invalid plan number`);
      page=id?planEditor(await api("plans/"+id),data,toast):planList(data,toast);
    }
    if(key==="server")page={html:server(data)};
    if(key==="storage")page={html:data.hardware||data.lacks?.storage?storage(data):empty(tr`Waiting for a storage reading`)};
    if(key==="projects")page=projects(data,decodeURIComponent(id||""));
    if(key==="requests")page={html:requests(data),wire:()=>wireRequests(reload)};
    if(page)root.innerHTML=page.html;
    if(key==="server"&&!data.lacks?.numbers)root.prepend(await loadPanel(propose));
  }
  return {root,wire:page?.wire,editor:page?.flush?page:null};
}
