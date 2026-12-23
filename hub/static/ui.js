import {formats,many,say,tr} from "./lang.js";
export const esc = value => String(value ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
export const empty = (msg,art="") => art ?
  '<div class="empty art"><img src="/img/'+esc(art)+'.webp" alt="" width="400" height="300" loading="lazy"><p>'+esc(msg)+'</p></div>' :
  '<div class="empty">'+esc(msg)+'</div>';
// A clickable chibi. `who` and `mood` pick the sprite; clicking waves when that sprite exists.
export const chibi = (who,mood,label,wave=true) =>
  '<button type="button" class="chibi" data-who="'+esc(who)+'" data-mood="'+esc(mood)+'"'+(wave?' data-wave="1"':'')+
  ' title="'+esc(label)+'" aria-label="'+esc(label)+'"><img src="/img/'+esc(who)+'_'+esc(mood)+'.webp" alt="" width="256" height="256"></button>';
export const when = at => at == null ? tr`time unknown` : formats.exact.format(at*1000);
export function age(at) {
  if (at == null) return tr`unknown`;
  const n = Date.now()/1000-at;
  if (n < -30) return tr`wrong time`;
  const seconds = Math.max(0,n);
  if (seconds<60) return tr`${Math.floor(seconds)} s ago`;
  if (seconds<3600) return tr`${Math.floor(seconds/60)} min ago`;
  if (seconds<86400) return tr`${Math.floor(seconds/3600)} h ago`;
  return tr`${Math.floor(seconds/86400)} ${many(Math.floor(seconds/86400),"day","days")} ago`;
}
export const source = at => at==null ? ("<time>"+tr`time unknown`+"</time>") :
  '<time data-at="'+esc(at)+'">'+esc(when(at))+' · '+age(at)+'</time>';
// The age alone, for values read at a glance. The full time is in the tooltip.
export const ago = at => at==null ? ("<time>"+tr`time unknown`+"</time>") :
  '<time data-at="'+esc(at)+'" data-brief title="'+esc(when(at))+'">'+age(at)+'</time>';
export function statePill(state,at,limit){
  return '<span class="pill" data-original="'+esc(state)+'" data-state="'+esc(state)+'" data-signal="'+esc(at)+'" data-limit="'+esc(limit)+'">'+esc(say(state))+'</span>';
}
export function tick(){
  document.querySelectorAll("time[data-at]").forEach(el=>{
    const at=Number(el.dataset.at);
    el.textContent=("brief" in el.dataset?"":when(at)+" · ")+age(at);
  });
  document.querySelectorAll("[data-signal]").forEach(el=>{
    const delta=Date.now()/1000-Number(el.dataset.signal);
    const state=delta < -30 || delta >= Number(el.dataset.limit) ? "Unknown" : el.dataset.original;
    el.dataset.state=state;
    el.textContent=say(state);
  });
}
export const bytes = n => {
  if(n == null) return tr`unknown`;
  let i=0, v=Math.abs(n);
  while(v>=1024 && i<4){ v/=1024; i++; }
  return (n<0?"−":"")+v.toFixed(i?1:0)+" "+["B","KiB","MiB","GiB","TiB"][i];
};
export const section = (title,body,extra="") => '<section><div class="section-head"><h2>'+esc(title)+'</h2>'+extra+'</div>'+body+'</section>';
export const grid = cards => '<div class="grid">'+cards.join("")+'</div>';
export const card = html => '<article class="card">'+html+'</article>';
export const pill = s => '<span class="pill">'+esc(say(s))+'</span>';
export const meta = s => '<small>'+esc(s)+'</small>';
export const opt = (v,label=v,selected=false) => '<option value="'+esc(v)+'"'+(selected?' selected':'')+'>'+esc(label)+'</option>';
export const table = (heads,rows,msg) => rows.length ? '<div class="table-scroll"><table><thead><tr>'+heads.map(h=>'<th>'+esc(h)+'</th>').join("")+'</tr></thead><tbody>'+rows.map(r=>'<tr>'+r.map(v=>'<td>'+v+'</td>').join("")+'</tr>').join("")+'</tbody></table></div>' : empty(msg);
export function hubLink(url){
  try { const u=new URL(url); if(["http:","https:"].includes(u.protocol)) return '<a href="'+esc(u.href)+'" rel="noreferrer">'+tr`Project workbench ↗`+"</a>"; } catch {}
  return "";
}
export function notice(message){ document.querySelector("#notice").textContent=message; }
export async function api(path, method="GET", data){
  const options={method,headers:{}};
  if(method!=="GET"){ options.headers={"Content-Type":"application/json","X-Hub":"1"}; options.body=JSON.stringify(data); }
  const response=await fetch("/api/"+path,options);
  const value=await response.json();
  if(!response.ok){ const e=new Error(say(value.error) || tr`Could not load`); e.status=response.status; throw e; }
  return value;
}
export const statuses=["Idea","Planned","In progress","Done","On hold"];
export const priorities=["Normal","High","Low"];

// Explain terminology without changing a message, a choice or an approval.
export function explainTerms(text){
  const entries=[
    [/\bhost\b|local Codex/i, tr`The host is the computer that runs these assistants. Local Codex is the AI service on it.`],
    [/sandbox/i, tr`A sandbox limits which files and networks a program can reach. It can also keep programs on the same computer from talking to each other.`],
    [/(effective|context) window/i, tr`The context window is how much the AI can read at once. Checking it compares the real number with the plan.`],
    [/(fixed|dedicated) script|codex-window/i, tr`A script is a list of steps written in advance. What it does here is what this request says.`],
    [/\bassignment|same card/i, tr`Assigning means giving a task to an assistant. The same card means going on with the original piece of work.`]
  ].filter(([pattern])=>pattern.test(text));
  if(!entries.length)return null;
  const help=document.createElement("details"), title=document.createElement("summary");
  title.textContent=tr`What do these words mean?`;
  help.className="term-help";
  help.append(title);
  for(const [,meaning] of entries){
    const line=document.createElement("p");
    line.textContent=meaning;
    help.append(line);
  }
  return help;
}
