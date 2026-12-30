// Picture reviews a project publishes. Columns are versions, rows are camera angles. Read-only.
import {many,tr} from "./lang.js";
import {ago,api,esc,when} from "./ui.js";
import {targets} from "./targets.js";
import {inChinese,toRead} from "./shown.js";

const names=Object.fromEntries(targets.map(t=>[t.id,t.title]));
document.addEventListener("joined",({detail:t})=>{names[t.id]=t.title;});
function source(space,set,r,c,small=false){
  const tag=set.cells[r][c].tag;
  return `/pictures/${space}/${set.id}/${r}-${c}`+(small?"/small":"")+(/^[a-f0-9]{12}$/.test(tag)?"?v="+tag:"");
}
const title=c=>[c.label,c.version&&c.version!==c.label?c.version:"",c.author].filter(Boolean).join(" · ");

// Without say(), the pictures belong to a report: one row, no versions to compare and nothing to answer.
export function enlarge(set,space,r,c,say){
  const box=document.createElement("dialog"),cells=set.cells;
  const from=(y,x,small)=>set.source?set.source(y,x)+(small?"/small":""):source(space,set,y,x,small);
  const unit=say?tr`version`:tr`picture`;
  box.className="picture-viewer"+(say?"":" plain");
  box.innerHTML=`<div class="row"><strong></strong><button type="button" data-act="pair" aria-pressed="false"></button><button type="button" data-act="actual">${tr`Actual size`}</button><button type="button" data-act="shut" aria-label="${tr`Close`}">${tr`Close`}</button></div>
    <div class="picture-stage"><figure class="reference" hidden><img alt=""><figcaption></figcaption></figure><figure class="main"><img alt=""><figcaption></figcaption></figure></div>
    <div class="row picture-steps"><button type="button" data-step="-1,0">${tr`↑ Previous angle`}</button><button type="button" data-step="0,-1">${tr`← Previous ${unit}`}</button>
      <button type="button" data-step="0,1">${tr`Next ${unit} →`}</button><button type="button" data-step="1,0">${tr`Next angle ↓`}</button>
      <button type="button" class="soft" data-verdict="${tr`Choose this`}">${tr`Choose this`}</button><button type="button" class="soft" data-verdict="${tr`Send back for changes`}">${tr`Send back`}</button><button type="button" class="soft" data-say title="${tr`Puts it into the mini chat’s draft, so you can go on from there`}">${tr`Discuss`}</button><small role="status" class="picture-status"></small></div>`;
  const stage=box.querySelector(".picture-stage"),pair=box.querySelector('[data-act="pair"]'),status=box.querySelector(".picture-status");
  let clear=0;
  const note=text=>{clearTimeout(clear);status.textContent=text;if(text)clear=setTimeout(()=>{if(status.textContent===text)status.textContent="";},5500);};
  // Compare with the first column, usually the reference drawing.
  let beside=innerWidth>=700;
  pair.textContent=tr`Side by side with ${set.columns[0].label}`;
  function show(figure,y,x){
    const img=figure.querySelector("img"),at=y+"-"+x;
    if(figure.dataset.at===at)return;
    figure.dataset.at=at;
    const caption=figure.querySelector("figcaption");
    caption.textContent=set.columns[x].label;
    delete caption.dataset.failed;
    // The preview shows at once while the original loads.
    const full=cells[y][x].original?img:new Image();
    figure.pending=full;
    if(full!==img){
      img.onerror=null;
      img.src=from(y,x,true);
      full.onload=()=>{if(figure.pending===full)img.src=full.src;};
    }
    full.onerror=()=>{
      if(figure.pending!==full)return;
      caption.dataset.failed="";
      caption.textContent=set.columns[x].label+" · "+tr`Original unavailable. No preview. Check the file location.`;
    };
    full.src=from(y,x);
  }
  // Skip views a version does not have.
  function find(dr,dc){
    for(let y=r+dr,x=c+dc;y>=0&&y<cells.length&&x>=0&&x<set.columns.length;y+=dr,x+=dc)if(cells[y][x])return [y,x];
    return null;
  }
  const step=b=>b.dataset.step.split(",").map(Number);
  function draw(){
    box.querySelector("strong").textContent=set.rows[r]+" · "+title(set.columns[c]);
    show(box.querySelector(".main"),r,c);
    // floating.js listens for this button and opens the chat over the picture.
    const discuss=box.querySelector("[data-say]");
    discuss.hidden=!Object.hasOwn(names,space);
    Object.assign(discuss.dataset,{to:space,
      say:tr`Picture “${set.title||set.rows[r]}” ${set.title?set.rows[r]+" · ":""}${title(set.columns[c])}: `});
    const reference=box.querySelector(".reference"),can=!!say&&c>0&&!!cells[r][0];
    pair.hidden=!can;
    pair.setAttribute("aria-pressed",beside);
    reference.hidden=!(can&&beside);
    stage.classList.toggle("pair",can&&beside);
    if(can&&beside)show(reference,r,0);
    for(const b of box.querySelectorAll("[data-step]"))b.disabled=!find(...step(b));
  }
  function move(dr,dc){const to=find(dr,dc);if(to){[r,c]=to;note("");draw();}}
  box.onclick=e=>{
    const b=e.target.closest("button");
    if(!b){if(e.target===box)box.close();return;}
    if("say" in b.dataset)return;
    if(b.dataset.step)move(...step(b));
    else if(b.dataset.act==="shut")box.close();
    else if(b.dataset.act==="pair"){beside=!beside;draw();}
    else if(b.dataset.act==="actual"){
      const on=stage.classList.toggle("actual");
      b.textContent=on?tr`Fit to window`:tr`Actual size`;
    }else if(b.dataset.verdict&&say)say(r,c,b.dataset.verdict,note);
  };
  box.onkeydown=e=>{
    const to={ArrowLeft:[0,-1],ArrowRight:[0,1],ArrowUp:[-1,0],ArrowDown:[1,0]}[e.key];
    if(to){e.preventDefault();move(...to);}
  };
  box.onclose=()=>{clearTimeout(clear);box.remove();};
  document.body.append(box);
  draw();
  box.showModal();
}

// The pictures of one report or question below base, large enough to judge at once. A tap opens the viewer.
export function gallery(base,name,space,pictures){
  const box=document.createElement("div");
  box.className="rp-pictures";
  // The preview shows at once. A large screen then gets the original of what is in view.
  const sharpen=new IntersectionObserver(entries=>{
    for(const {target,isIntersecting} of entries)if(isIntersecting){
      sharpen.unobserve(target);
      const full=new Image();
      full.onload=()=>{target.src=full.src;};
      full.src=target.src.replace(/\/small$/,"");
    }
  });
  pictures.forEach(({width,height,original},n)=>{
    const button=document.createElement("button"),img=document.createElement("img");
    button.type="button";button.className="rp-picture";
    button.setAttribute("aria-label",tr`Enlarge picture ${n+1}`);
    if(width)button.style.setProperty("--shape",width+"/"+height);
    img.loading="lazy";img.alt=tr`${name}, picture ${n+1}`;img.src=`${base}/${n}`+(original?"":"/small");
    img.onerror=()=>button.replaceChildren(tr`Image unavailable. Nothing shown. Reload the page.`);
    button.onclick=()=>enlarge({id:base,rows:[name],cells:[pictures],columns:pictures.map((_,k)=>({label:tr`Picture ${k+1} of ${pictures.length}`})),
      source:(_,k)=>base+"/"+k},space,0,n);
    button.append(img);box.append(button);
    if(!original&&innerWidth>=731)sharpen.observe(img);
  });
  return box;
}

// quote(text,now) adds one line to the controller's draft. With now, the small window opens to finish the sentence.
export async function picturesPage({space,id,quote,go,toast,seen,home}){
  const root=document.createElement("div");
  root.className="workspace pictures-page";
  const {sets}=await api("pictures/"+space);
  if(!sets.length){
    root.innerHTML=`<p class="empty">${tr`${names[space]} has no pictures yet. Whenever the controller makes a set to compare, it shows up here.`}</p>`;
    return root;
  }
  const set=await api("pictures/"+space+"/"+(sets.some(s=>s.id===id)?id:sets[0].id));
  // The owner may already have left before the set arrived.
  if(set.id===sets[0].id)requestAnimationFrame(()=>{
    if(root.isConnected&&!document.hidden)api("pictures/"+space+"/"+set.id,"POST",{seen:true}).then(()=>seen(set.id),()=>{});
  });
  let lines=0;
  const shape=set.cells.flat().find(c=>c?.width&&c.height);
  root.innerHTML=`<div class="row picture-head"><h2>${toRead(set.title,space)}</h2><span class="latest">${set.id===sets[0].id?tr`Latest set`:tr`Earlier set`}</span><small>${set.at?tr`added ${ago(set.at)}`+" · "+when(set.at):tr`time unknown`}</small>
      ${sets.length>1?`<select class="push" aria-label="${tr`Another set of pictures`}">${sets.map(s=>`<option value="${s.id}"${s.id===set.id?" selected":""}>${esc(inChinese(s.title,space)||s.title)}${s.at?" · "+when(s.at):""}</option>`).join("")}</select>`:""}
      ${set.id===sets[0].id?'<button type="button" class="soft picture-home"></button>':""}</div>
    ${set.note?`<details class="picture-note" open><summary>${tr`What to look for`}</summary><p>${toRead(set.note,space)}</p></details>`:""}
    <div class="picture-scroll"><div class="picture-grid">
      <div class="picture-heads">${set.columns.map((c,n)=>`<div class="picture-column"><b title="${esc(title(c))}">${esc(c.label)}</b>
        <div class="row"><button type="button" data-column="${n}" data-verdict="${tr`Choose`}">${tr`Choose`}</button><button type="button" data-column="${n}" data-verdict="${tr`Send back for changes`}">${tr`Send back`}</button><button type="button" data-column="${n}" data-verdict="">${tr`Discuss`}</button></div></div>`).join("")}</div>
      ${set.rows.map((name,r)=>set.columns.map((c,n)=>{
        const label=esc(name+" · "+title(c));
        return `<div class="picture-cell${set.cells[r][n]?"":" none"}">${set.cells[r][n]?`<button type="button" class="picture-open" data-at="${r},${n}" aria-label="${tr`Enlarge ${label}`}"><img loading="lazy" alt="${label}" src="${source(space,set,r,n,true)}"></button>`:tr`No picture from this angle`}
          ${n?"":`<span class="picture-angle">${esc(name)}</span>`}</div>`;
      }).join("")).join("")}
    </div></div>
    <div class="picture-draft row" hidden><span></span><button type="button" class="primary">${tr`Go to the chat`}</button></div>`;
  const grid=root.querySelector(".picture-grid");
  grid.style.setProperty("--columns",set.columns.length);
  if(shape)grid.style.setProperty("--shape",shape.width+"/"+shape.height);
  for(const img of root.querySelectorAll("img"))img.onerror=()=>{img.closest(".picture-cell").replaceChildren(tr`Image unavailable. Nothing shown. Ask the controller to check it.`);};
  const say=(r,c,verdict,notice=toast)=>{
    if(!quote(tr`Picture “${set.title}” ${r==null?tr`whole version`:set.rows[r]} · ${title(set.columns[c])}: ${verdict}`,!verdict)){notice(tr`Draft too long or being sent. Nothing inserted. Check the chat draft.`);return;}
    if(!verdict)return;
    lines++;
    const bar=root.querySelector(".picture-draft");
    bar.hidden=false;
    bar.firstElementChild.textContent=tr`${lines} ${many(lines,"comment is","comments are")} in your draft to the ${names[space]} controller, who sees them only after you send.`;
    notice(tr`Noted: ${verdict}`);
  };
  root.onclick=e=>{
    const b=e.target.closest("[data-at],[data-column]");
    if(b?.dataset.column)say(null,Number(b.dataset.column),b.dataset.verdict);
    else if(b)enlarge(set,space,...b.dataset.at.split(",").map(Number),say);
    else if(e.target.closest(".picture-draft button"))go("chat/"+space);
  };
  // The newest set is also listed in the host until the owner has seen enough of it.
  const keep=root.querySelector(".picture-home"),label=()=>{keep.textContent=home.away()?tr`Put back into ${names.host}`:tr`Seen. Remove it from ${names.host}`;};
  if(keep){label();keep.onclick=async()=>{keep.disabled=true;await home.put(!home.away(),set.id);keep.disabled=false;label();};}
  const pick=root.querySelector("select");
  if(pick)pick.onchange=()=>go("pictures/"+space+"/"+pick.value);
  return root;
}
