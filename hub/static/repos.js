// The Git page: one card for each repository, its branch, changes, distance to its upstream and its last commits.
import {tr} from "./lang.js";
import {esc,empty,ago,section,card} from "./ui.js";

const branch=r=>r.empty?tr`No commits yet`:r.branch?esc(r.branch):r.detached?tr`Not on a branch`:"";
const counts=r=>tr`${r.changed} changed · ${r.new} new · ${r.deleted} deleted`;
const track=r=>{
  const parts=[];
  if(r.ahead)parts.push(tr`${r.ahead} ahead`);
  if(r.behind)parts.push(tr`${r.behind} behind`);
  return parts.join(" · ");
};
function files(r){
  if(!r.files.length && !r.hidden)return "";
  const tail=[r.more?tr`${r.more} more`:"",r.hidden?tr`${r.hidden} hidden`:""].filter(Boolean).join(" · ");
  return '<div class="repo-files">'+r.files.map(f=>'<code>'+esc(f)+'</code>').join("")+(tail?'<p class="meta">'+tail+'</p>':"")+'</div>';
}
function commits(r){
  if(!r.commits.length)return "";
  return '<div class="repo-commits">'+r.commits.map(c=>'<div class="repo-commit"><code>'+esc(c.id)+'</code><span>'+esc(c.subject)+'</span>'+ago(c.at)+'</div>').join("")+'</div>';
}
function repo(r){
  if(r.error)return card('<div class="row"><h3>'+esc(r.title)+'</h3></div><p class="meta">'+tr`This repository cannot be read`+'</p>'+ago(r.at));
  const tag=branch(r);
  const head='<summary><span class="repo-title">'+esc(r.title)+'</span>'+(tag?'<span class="repo-branch">'+tag+'</span>':"")+
    '<span class="repo-counts">'+counts(r)+'</span>'+(track(r)?'<span class="repo-track">'+track(r)+'</span>':"")+
    (r.last?'<span class="repo-last">'+esc(r.last.subject)+'</span>'+ago(r.last.at):'')+'</summary>';
  return '<details class="panel repo">'+head+files(r)+commits(r)+'</details>';
}
export function reposPage(data){
  if(!data.at)return section("Git",empty(tr`Waiting for the first reading, about a minute`));
  const rest=data.rest.length?'<p class="meta repos-rest">'+tr`Not a repository: ${esc(data.rest.join(tr`, `))}`+'</p>':"";
  return section("Git",'<div class="grid repos">'+data.rows.map(repo).join("")+'</div>'+rest,ago(data.at));
}
