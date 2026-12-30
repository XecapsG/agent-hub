// The page Files: one button for each project, its files as folders that open, and one file beside them. hub/files.py
import {many,tr} from "./lang.js";
import {searchFor,api,esc,empty,ago,bytes,scrollStrip,when} from "./ui.js";

const MOST=200;
// Stays while the page is open, so that coming back shows the same place.
const kept={project:"",query:"",open:new Set()};
const byName=new Intl.Collator(undefined,{numeric:true,sensitivity:"base"}).compare;

function tree(files){
  const root={folders:new Map(),files:[],count:0};
  for(const file of files){
    const parts=file.path.split("/"),name=parts.pop();
    let node=root;
    node.count++;
    parts.forEach((part,i)=>{
      if(!node.folders.has(part))node.folders.set(part,{path:parts.slice(0,i+1).join("/"),folders:new Map(),files:[],count:0});
      node=node.folders.get(part);
      node.count++;
    });
    node.files.push({...file,name});
  }
  return root;
}
const fileRow=(file,name)=>`<button type="button" class="fl-file" data-id="${file.id}" title="${esc(file.path)}">${esc(name)}</button>`;
const inside=node=>[...node.folders].sort((a,b)=>byName(a[0],b[0])).map(([name,folder])=>
  `<details data-folder="${esc(folder.path)}"${kept.open.has(folder.path)?" open":""}><summary><span>${esc(name)}</span><small>${folder.count}</small></summary><div></div></details>`).join("")+
  node.files.sort((a,b)=>byName(a.name,b.name)).map(file=>fileRow(file,file.name)).join("");
const why={
  private:tr`Project access restricted. Files hidden. Check project permissions.`,
  broken:tr`The Hub could not read the project’s file access settings. Tell the host controller. Files stay hidden until this is fixed.`,
  none:tr`Not a Git repository yet`,
  foreign:tr`Repository outside project. Contents hidden. Check its location.`,
  error:tr`Repository unreadable. Nothing loaded. Check the repository location.`,
  reading:tr`Reading…`,
};
const kinds={
  large:tr`Image over 12 MB. Not opened. View it in the project.`,
  secret:tr`File contains a private key. Contents hidden. Check the selected file.`,
  other:tr`File is neither text nor an image. Not opened. View it in the project.`,
};
function gitLine(git){
  if(!git)return "";
  const more=[git.ahead?tr`${git.ahead} ahead`:"",git.behind?tr`${git.behind} behind`:""].filter(Boolean);
  const branch=git.empty?tr`No commits yet`:git.branch?esc(git.branch):tr`Not on a branch`;
  return `<b>${branch}</b><span>${[tr`${git.changed} changed · ${git.new} new · ${git.deleted} deleted`,...more].join(" · ")}</span>`;
}

export async function filesPage(focus,toast){
  const root=document.createElement("div");
  root.className="fl-page";
  const {projects}=await api("files");
  const shown=projects.filter(p=>p.state!=="none"),rest=projects.filter(p=>p.state==="none");
  if(!shown.length){root.innerHTML=empty(tr`Not a Git repository yet`);return root;}
  const wanted=focus&&shown.find(p=>p.space===focus);
  if(wanted)choose(wanted.key);
  if(!shown.some(p=>p.key===kept.project))choose(shown[0].key);
  root.innerHTML=`<div class="fl-projects ov-filter" role="group" aria-label="${tr`Choose a project`}">${shown.map(p=>`<button type="button" data-project="${p.key}">${esc(p.title)}</button>`).join("")}</div>
    <div class="fl-line"><span class="fl-git"></span><span class="fl-age"></span><button type="button" class="soft" data-again>${tr`Read again`}</button><button type="button" class="soft" data-go="git">Git</button></div>
    <div class="fl-body" data-pane="list"><div class="fl-side"><input type="search" aria-label="${tr`Search files`}" placeholder="${tr`Search files`}" autocomplete="off" spellcheck="false">
      <div class="fl-list" role="region" aria-label="${tr`List of files`}" tabindex="-1"></div></div>
      <div class="fl-view" role="region" aria-label="${tr`File`}" tabindex="-1"></div></div>
    ${rest.length?`<p class="meta fl-rest">${tr`Folder is not a repository. Nothing loaded. Check the project folder.`} ${esc(rest.map(p=>p.title).join(tr`, `))}</p>`:""}`;
  const $=name=>root.querySelector(name),body=$(".fl-body"),list=$(".fl-list"),pane=$(".fl-view"),search=$("input");
  scrollStrip($(".fl-projects"));
  let data=null,folders=null,turn=0,file=0,chosen=null,before=[0,0];
  search.value=kept.query;

  function choose(key){
    if(kept.project!==key)kept.open.clear();
    kept.project=key;
  }
  const node=path=>path.split("/").reduce((at,part)=>at.folders.get(part),folders);
  // A folder is drawn when it opens. Twenty thousand rows at once would hold the page up.
  function fill(box){
    const place=box.lastElementChild;
    if(!box.open||place.childNodes.length)return;
    place.innerHTML=inside(node(box.dataset.folder));
    place.querySelectorAll(":scope>details").forEach(fill);
    marked();
  }
  function marked(){
    for(const b of list.querySelectorAll("[data-id]"))b.setAttribute("aria-current",b.dataset.id===chosen);
  }
  function drawList(){
    const query=kept.query.trim();
    if(data.state!=="open"){
      list.innerHTML=data.state==="broken"?`<button type="button" class="soft" data-go="chat/host">${esc(why.broken)}</button>`:empty(why[data.state]||why.error);
      search.hidden=true;return;
    }
    search.hidden=false;
    if(query){
      const matches=searchFor(query),found=data.files.filter(f=>matches([f.path]));
      list.innerHTML=(found.slice(0,MOST).map(f=>fileRow(f,f.path)).join("")||empty(tr`No file matches`))+(found.length>MOST?`<p class="meta">${tr`${found.length-MOST} more`}</p>`:"");
    }else{
      const left=[data.more?tr`${data.more} more`:"",data.hidden?tr`${data.hidden} hidden`+" · "+tr`keys, databases, chats and private folders`:""].filter(Boolean).join(" · ");
      list.innerHTML=(inside(folders)||empty(tr`Empty repository`))+(left?`<p class="meta">${left}</p>`:"");
      list.querySelectorAll(":scope>details").forEach(fill);
    }
    marked();
  }
  async function load(){
    const n=++turn;
    for(const b of root.querySelectorAll("[data-project]")){
      const on=b.dataset.project===kept.project;
      b.setAttribute("aria-pressed",on);
      if(on&&root.isConnected)b.scrollIntoView({block:"nearest",inline:"nearest"});
    }
    // The list on the server is read beside the requests. The old one stays until the new one is there.
    for(let wait=500;;wait=Math.min(wait*1.5,4000)){
      let got;
      try{got=await api("files/"+kept.project);}
      catch(err){
        if(n!==turn)return;
        // The Hub has started again and gives every project a new mark.
        const now=err.status===404&&(await api("files").catch(e=>{if(n!==turn)return null;throw e;}))?.projects,old=projects.find(p=>p.key===kept.project)?.folder;
        if(n!==turn)return;
        const same=now&&now.find(p=>p.folder===old);
        if(!same||same.key===kept.project)throw err;
        for(const b of root.querySelectorAll("[data-project]")){
          const project=projects.find(p=>p.key===b.dataset.project),next=now.find(p=>p.folder===project.folder);
          if(next)b.dataset.project=project.key=next.key;
        }
        kept.project=same.key;
        continue;
      }
      if(n!==turn)return;
      const same=data?.key===got.key&&data.state===got.state&&JSON.stringify(data.files)===JSON.stringify(got.files),top=list.scrollTop;
      data=got;
      $(".fl-git").innerHTML=gitLine(data.git);
      $(".fl-age").innerHTML=(data.at?ago(data.at):"")+(data.reading?" · "+tr`Reading…`:"");
      if(!same){folders=tree(data.files);drawList();list.scrollTop=top;}
      if(!data.reading)return;
      await new Promise(done=>setTimeout(done,wait));
      if(n!==turn||!root.isConnected)return;
    }
  }
  function close(){
    file++;chosen=null;marked();
    body.dataset.pane="list";
    pane.innerHTML=empty(tr`Choose a file`);
  }
  async function open(id){
    const n=++file,row=data.files.find(f=>f.id===id);
    if(!row)return;
    const project=kept.project,box=root.closest(".workspace");
    if(body.dataset.pane==="list")before=[list.scrollTop,box.scrollTop];
    chosen=id;marked();
    body.dataset.pane="file";
    const back=`<button type="button" class="soft fl-back" data-back>${tr`← Back`}</button>`;
    pane.innerHTML=back+empty(why.reading);
    let got,problem="";
    try{got=await api("files/"+project+"/"+id);}catch(err){problem=err.message;}
    if(n!==file)return;
    pane.innerHTML=`<div class="fl-head">${back}<div><code>${esc(row.path)}</code>${got?`<small>${bytes(got.size)} · ${when(got.at)}</small>`:""}</div>
      <button type="button" class="soft" data-copy>${tr`Copy path`}</button></div>`;
    const part=document.createElement("div");
    pane.append(part);
    pane.scrollTop=0;
    if(!got)part.innerHTML=empty(problem);
    else if(got.kind==="picture"){
      const image=new Image(),address="/files/"+project+"/"+id;
      image.alt=row.path;
      image.onerror=()=>{part.innerHTML=empty(kinds.other);};
      image.src=address;
      part.append(image);
    }else if(got.kind==="markdown"){part.className="formatted";part.innerHTML=got.html;}
    else if(got.kind==="text"){
      // Two columns, so that copying the text leaves the numbers behind.
      part.className="fl-code";
      const numbers=document.createElement("pre"),text=document.createElement("pre");
      const lines=got.text.split(/\r\n|\r|\n/);
      if(lines.length>1&&!lines.at(-1))lines.pop();
      numbers.textContent=lines.map((_,i)=>i+1).join("\n");
      numbers.setAttribute("aria-hidden","true");
      text.textContent=lines.join("\n");
      text.tabIndex=0;
      part.append(numbers,text);
    }else part.innerHTML=empty(kinds[got.kind]||kinds.other);
    if(got?.covered)part.insertAdjacentHTML("beforebegin",`<p class="meta">${tr`${got.covered} ${many(got.covered,"place that looks like a key was","places that look like keys were")} covered`}</p>`);
    if(got?.cut&&got.kind==="text")part.insertAdjacentHTML("beforebegin",`<p class="meta">${tr`Only the first 512 KB are shown`}</p>`);
    if(matchMedia("(max-width:730px)").matches){box.scrollTop=0;pane.focus({preventScroll:true});}
  }
  const failed=err=>{list.innerHTML=empty(err.message);};
  search.oninput=()=>{kept.query=search.value;if(data)drawList();};
  list.addEventListener("toggle",e=>{
    const box=e.target;
    if(!box.dataset.folder)return;
    box.open?kept.open.add(box.dataset.folder):kept.open.delete(box.dataset.folder);
    fill(box);
  },true);
  root.onclick=async e=>{
    const b=e.target.closest("button");
    if(!b)return;
    if(b.dataset.project){
      choose(b.dataset.project);data=null;list.innerHTML=empty(why.reading);
      $(".fl-git").textContent=$(".fl-age").textContent="";
      close();load().catch(failed);
    }else if("again" in b.dataset)load().catch(failed);
    else if(b.dataset.id)open(b.dataset.id);
    else if("back" in b.dataset){
      const back=chosen;
      close();
      list.scrollTop=before[0];root.closest(".workspace").scrollTop=before[1];
      list.querySelector(`[data-id="${back}"]`)?.focus({preventScroll:true});
    }else if("copy" in b.dataset){
      try{await navigator.clipboard.writeText(data.files.find(f=>f.id===chosen).path);toast(tr`Path copied`);}
      catch{toast(tr`Copy failed. Original kept. Select the text to copy manually.`);}
    }
  };
  close();
  list.innerHTML=empty(why.reading);
  // After the page has taken this in.
  setTimeout(()=>load().catch(failed));
  return root;
}
