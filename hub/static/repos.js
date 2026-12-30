// The Git page: one card for each repository, its branch, changes, distance to its upstream and its last commits.
import {many,tr} from "./lang.js";
import {esc,empty,ago,section,card} from "./ui.js";

const branch=r=>r.empty?tr`No commits yet`:r.branch?esc(r.branch):r.detached?tr`Not on a branch`:"";
const counts=r=>tr`${r.changed} changed · ${r.new} new · ${r.deleted} deleted`;
const track=r=>{
  const parts=[];
  if(r.ahead)parts.push(tr`${r.ahead} ahead`);
  if(r.behind)parts.push(tr`${r.behind} behind`);
  return parts.join(" · ");
};
function change(mark,label){
  return mark?'<details data-change="'+esc(mark)+'"><summary>'+label+'</summary><div class="repo-result"></div></details>':label;
}
function files(r,prefix=""){
  if(!r.files.length && !r.hidden)return "";
  const tail=[r.more?tr`${r.more} more`:"",r.hidden?tr`${r.hidden} hidden`:""].filter(Boolean).join(" · ");
  return '<div class="repo-files">'+r.files.map((f,i)=>change(r.marks&&prefix+r.marks[i],'<code>'+esc(f)+'</code>')).join("")+(tail?'<p class="meta">'+tail+'</p>':"")+'</div>';
}
function commits(r){
  if(!r.commits.length)return "";
  return '<div class="repo-commits">'+r.commits.map(c=>change(c.mark,'<span class="repo-commit"><code>'+esc(c.id.slice(0,8))+'</code><span>'+esc(c.subject)+'</span>'+ago(c.at)+'</span>')).join("")+'</div>';
}
function repo(r){
  if(r.error)return card('<div class="row"><h3>'+esc(r.title)+'</h3></div><p class="meta">'+tr`Repository unreadable. Nothing loaded. Check the repository location.`+'</p>'+ago(r.at));
  const tag=branch(r);
  const head='<summary><span class="repo-title">'+esc(r.title)+'</span>'+(tag?'<span class="repo-branch">'+tag+'</span>':"")+
    '<span class="repo-counts">'+counts(r)+'</span>'+(track(r)?'<span class="repo-track">'+track(r)+'</span>':"")+'</summary>';
  return '<details class="panel repo">'+head+files(r)+commits(r)+'</details>';
}
export function reposPage(data){
  if(!data.at)return section("Git",empty(tr`Waiting for the first reading, about a minute`));
  const rest=data.rest.length?'<p class="meta repos-rest">'+tr`Folder is not a repository. Nothing loaded. Check the project folder.`+" "+esc(data.rest.join(tr`, `))+'</p>':"";
  return section("Git",'<div class="grid repos">'+data.rows.map(repo).join("")+'</div>'+rest,ago(data.at));
}

export function wireRepos(root,api){
  for(const box of root.querySelectorAll("[data-change]")){
    const result=box.querySelector(".repo-result"),key=box.dataset.change;
    box.addEventListener("toggle",async()=>{
      if(!box.open||result.textContent)return;
      result.textContent=tr`Loading…`;
      try{
        const data=await api("git/"+key);
        if(data.state==="unavailable")result.textContent=tr`Repository unreadable. Nothing loaded. Check the repository location.`;
        else if(data.files){
          result.innerHTML=files(data,key+"/")||tr`No changes to show`;
          wireRepos(result,api);
        }else if(data.text){
          const rows=data.text.slice(0,-1).split("\n").map((line,i)=>{
            const kind=i<2||line.startsWith("@@")?"meta":line.startsWith("+")?"repo-add":line.startsWith("-")?"repo-del":"";
            return '<span class="'+kind+'">'+esc(line)+'</span>';
          });
          result.innerHTML='<pre>'+rows.join("\n")+'</pre>'+(data.left?'<p class="meta">'+tr`${data.left} ${many(data.left,"line","lines")} omitted (${data.bytes} bytes)`+'</p>':"");
        }else result.textContent=tr`No changes to show`;
      }catch{
        result.textContent=tr`Repository unreadable. Nothing loaded. Check the repository location.`;
      }
    });
  }
}
