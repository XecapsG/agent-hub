import {serverNow,syncClock} from "./clock.js";
import {formats,many,say,tr} from "./lang.js";
// Fold only for comparison. Keep the original path or id for opening a result.
export function searchFor(query){
  const fold=text=>text.normalize("NFKC").toLowerCase();
  const words=fold(query).split(/\s+/).filter(Boolean);
  if(!words.length)return ()=>true;
  return values=>{
    const text=fold(values.join(" "));
    return words.every(word=>text.includes(word));
  };
}
export const esc = value => String(value ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
// A fold whose inside is built when it is opened for the first time.
export function fold(name,build){
  const box=document.createElement("details"),head=document.createElement("summary");
  box.className="st-more";
  head.textContent=name;
  box.append(head);
  box.ontoggle=()=>{if(box.open&&box.childElementCount===1)box.append(...[build()].flat());};
  return box;
}
export const empty = (msg,art="") => art ?
  '<div class="empty art"><img src="/img/'+esc(art)+'.webp" alt="" width="400" height="300" loading="lazy"><p>'+esc(msg)+'</p></div>' :
  '<div class="empty">'+esc(msg)+'</div>';
export const chibi = (who,mood,label) =>
  '<button type="button" class="chibi" data-who="'+esc(who)+'" data-mood="'+esc(mood)+'"'+
  ' title="'+esc(label)+'" aria-label="'+esc(label)+'"><img src="/img/'+esc(who)+'_'+esc(mood)+'.webp" alt="" width="256" height="256"></button>';
// A missing clock may arrive as the Unix epoch. Keep it out of live timers.
const knownTime=at=>Number.isFinite(at)&&at>=Date.UTC(1971,0,1)/1000&&at<=8.64e12;
export const when = at => !knownTime(at) ? tr`time unknown` : formats.exact.format(at*1000);
export function age(at) {
  if (!knownTime(at)) return tr`unknown`;
  const n = serverNow()/1000-at;
  if (n < -30) return tr`wrong time`;
  const seconds = Math.max(0,n);
  if (seconds<60) return tr`${Math.floor(seconds)} s ago`;
  if (seconds<3600) return tr`${Math.floor(seconds/60)} min ago`;
  if (seconds<86400) return tr`${Math.floor(seconds/3600)} h ago`;
  return tr`${Math.floor(seconds/86400)} ${many(Math.floor(seconds/86400),"day","days")} ago`;
}
export const source = at => !knownTime(at) ? ("<time>"+tr`time unknown`+"</time>") :
  '<time data-at="'+esc(at)+'">'+esc(when(at))+' · '+age(at)+'</time>';
// The age alone, for values read at a glance. The full time is in the tooltip.
export const ago = at => !knownTime(at) ? ("<time>"+tr`time unknown`+"</time>") :
  '<time data-at="'+esc(at)+'" data-brief title="'+esc(when(at))+'">'+age(at)+'</time>';
// The age in the tooltip only. It runs on as well.
const seen=at=>when(at)+' · '+age(at);
export const aged=at=>!knownTime(at)?`title="${esc(when(at))}"`:`data-aged="${Number(at)}" title="${esc(seen(at))}"`;
// A number that was measured. The server says until when it counts (`until`). After that it is dimmed and says so, also on a page that
// is only left open: tick() looks at the clock.
export const isOld=q=>!q||!!q.old||q.until<=serverNow()/1000;
export const holds=q=>`data-until="${q.old?0:Number(q.until)}"${isOld(q)?" data-old":""}`;
export const stale=()=>`<i class="stale"> · ${tr`old reading`}</i>`;
export const reading=(q,html)=>{
  const reset=q.left!=null&&q.reset;
  if(reset&&reset<=serverNow()/1000)return "—";
  return `<span ${holds(q)}${reset?` data-renew="${Number(reset)}"`:""}>${html}${stale()}</span>`;
};
// What the computer measures itself comes every few seconds. After three minutes it says nothing about now.
export const sampled=(at,limit=180)=>({until:at&&at<=serverNow()/1000+30?at+limit:0});
export function statePill({state,activityCode="unknown"},at,limit){
  return '<span class="pill" data-original="'+esc(state)+'" data-code="'+esc(activityCode)+'" data-state="'+esc(activityCode)+'" data-signal="'+esc(at)+'" data-limit="'+esc(limit)+'">'+esc(say(state))+'</span>';
}
export function tick(){
  document.querySelectorAll("time[data-at]").forEach(el=>{
    const at=Number(el.dataset.at);
    const text=("brief" in el.dataset?"":when(at)+" · ")+age(at);
    if(el.textContent!==text)el.textContent=text;
  });
  for(const el of document.querySelectorAll("[data-aged]"))el.title=seen(Number(el.dataset.aged));
  for(const el of document.querySelectorAll("[data-until]"))el.toggleAttribute("data-old",isOld({until:Number(el.dataset.until)}));
  for(const el of document.querySelectorAll("[data-renew]")){
    if(Number(el.dataset.renew)<=serverNow()/1000)el.replaceWith("—");
  }
  document.querySelectorAll("[data-signal]").forEach(el=>{
    const delta=serverNow()/1000-Number(el.dataset.signal);
    const old=delta < -30 || delta >= Number(el.dataset.limit);
    el.dataset.state=old?"unknown":el.dataset.code;
    el.textContent=say(old?"Unknown":el.dataset.original);
  });
}
export const contextPercent=s=>s.used!=null&&s.size?100*s.used/s.size:null;
export const hours=s=>s<5400?tr`${Math.round(s/60)} min`:s<36000?tr`${(s/3600).toFixed(1)} h`:tr`${Math.round(s/3600)} h`;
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
export const opt = (v,label=v,selected=false) => '<option value="'+esc(v)+'"'+(selected?' selected':'')+'>'+esc(label)+'</option>';
// `cls` "stacked": on a phone each row becomes a small list, because the table is too wide to be read there.
export const table = (heads,rows,msg,cls="") => rows.length ? '<div class="table-scroll '+cls+'"><table><thead><tr>'+heads.map(h=>'<th>'+esc(h)+'</th>').join("")+'</tr></thead><tbody>'+rows.map(r=>'<tr>'+r.map((v,i)=>cls?'<td data-name="'+esc(heads[i])+'"><div>'+v+'</div></td>':'<td>'+v+'</td>').join("")+'</tr>').join("")+'</tbody></table></div>' : empty(msg);
// A horizontal strip fades at each end that goes on, and brings its chosen button into sight.
const markEdge=bar=>{
  const left=bar.scrollLeft>1,right=bar.scrollLeft+bar.clientWidth<bar.scrollWidth-1;
  bar.dataset.fade=left&&right?"both":left?"left":right?"right":"";
};
const stripWatch=globalThis.ResizeObserver?new ResizeObserver(all=>{for(const {target} of all)markEdge(target);}):null;
export function scrollStrip(bar){
  if(!bar)return;
  bar.addEventListener("scroll",()=>markEdge(bar),{passive:true});
  stripWatch?.observe(bar);
  // Only the strip moves. scrollIntoView would pull the page back to it as well, away from where a tap has just led.
  requestAnimationFrame(()=>{
    const on=bar.querySelector("[aria-pressed=true]")?.getBoundingClientRect(),room=bar.getBoundingClientRect();
    if(on)bar.scrollLeft+=on.left<room.left?on.left-room.left:Math.max(0,Math.min(on.right-room.right,on.left-room.left));
    markEdge(bar);
  });
}
export function hubLink(url){
  try { const u=new URL(url); if(["http:","https:"].includes(u.protocol)) return '<a href="'+esc(u.href)+'" rel="noreferrer">'+tr`Project workbench ↗`+"</a>"; } catch {}
  return "";
}
export function notice(message){ document.querySelector("#notice").textContent=message; }
// An answer that does not come gets one plain sentence, whatever the browser calls it. `away` says that asking again can help.
const away=()=>Object.assign(new Error(tr`Server not responding. Result unconfirmed. Check the latest record.`),{away:true});
// A bad network does not refuse, it keeps silent. After this long the page says so instead of waiting for minutes.
export const patience=(ms=30000)=>{
  if(AbortSignal.timeout)return AbortSignal.timeout(ms);
  const timer=new AbortController();
  setTimeout(()=>timer.abort(new DOMException("Timed out","TimeoutError")),ms);
  return timer.signal;
};
export const reach=request=>request.catch(err=>{throw err.name==="AbortError"?err:away();});
// How many seconds the clock of this device is ahead of the server's, by the last answer.
export let ahead=0;
export async function answer(request,failed=tr`Could not load new content. Nothing updated. Reload the page.`,started=Date.now()){
  const response=await reach(request);
  syncClock(response,started);
  ahead=(Date.now()-serverNow())/1000;
  // A server that restarts, or the way to it, may send half an answer or an empty page.
  const value=await response.json().catch(err=>{if(err.name==="AbortError")throw err;if(response.ok||response.status>=500)throw away();return {};});
  if(!response.ok){
    const e=new Error(say(value?.error,failed));e.status=response.status;
    if(typeof value?.uncertain==="boolean")e.uncertain=value.uncertain;
    if(typeof value?.recorded==="boolean")e.recorded=value.recorded;
    throw e;
  }
  return value;
}
export async function api(path, method="GET", data, headers={}, signal){
  const options={method,headers,signal:patience()};
  if(signal&&AbortSignal.any)options.signal=AbortSignal.any([signal,options.signal]);
  else if(signal){
    // Older WebViews still need both the deadline and cancellation when the query changes.
    const both=new AbortController();
    for(const source of [signal,options.signal]){
      if(source.aborted)both.abort(source.reason);
      else source.addEventListener("abort",()=>both.abort(source.reason),{once:true});
    }
    options.signal=both.signal;
  }
  if(method!=="GET"){ options.headers={...headers,"Content-Type":"application/json","X-Hub":"1"}; options.body=JSON.stringify(data); }
  return answer(fetch("/api/"+path,options),method==="GET"?undefined:tr`Submission unconfirmed. Check the latest record.`);
}
export const statuses=["Idea","Planned","In progress","Done","On hold"];
export const priorities=["Normal","High","Low"];

// Explain terminology without changing a message, a choice or an approval.
export function explainTerms(text){
  const entries=[
    [/\bhost\b|local Codex/i, tr`The host runs these helpers. Local Codex is the AI service on it.`],
    [/sandbox/i, tr`A sandbox limits which files and networks a program can reach. It can also keep programs on the same computer from talking to each other.`],
    [/(effective|context) window/i, tr`The context window is how much the AI can read at once. Checking it compares the real number with the plan.`],
    [/(fixed|dedicated) script|codex-window/i, tr`A script is a list of steps written in advance. What it does here is stated in this request.`],
    [/\bassignment|same card/i, tr`An assignment gives a task to a helper. The same card means the same task continues.`]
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
