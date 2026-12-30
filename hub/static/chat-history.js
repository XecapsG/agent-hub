// Read stored words in small windows. Leave the live chat, its folds and its draft in place.
import {deviceFormat,formats,locale,tr} from "./lang.js";
import {panelOf,readChat} from "./chat.js";

const date=deviceFormat(locale,{dateStyle:"full"});
function dayRange(day){
  if(!day)return {start:"",end:""};
  const start=new Date(day+"T00:00:00"),end=new Date(start);
  end.setHours(24,0,0,0);
  return {start:String(+start),end:String(+end)};
}
function add(parent,tag,text){
  const el=document.createElement(tag);
  if(text!==undefined)el.textContent=text;
  parent.append(el);
  return el;
}
function button(parent,text,click){
  const el=add(parent,"button",text);
  el.type="button";
  el.onclick=click;
  return el;
}

export function openHistory({target,around,withFiles,modal,sheet,panel}){
  const chat=panelOf(target);
  modal(tr`Search this chat`,`<div class="chat-history">
    <form autocomplete="off">
      <input type="search" maxlength="160" aria-label="${tr`Search message text`}" placeholder="${tr`Search message text`}">
      <input type="date" aria-label="${tr`Local date (optional)`}">
      <button class="primary">${tr`Search`}</button>
    </form>
    <small role="status"></small>
    <div class="matches" tabindex="0"></div>
    <div class="row" hidden><button class="back-results">${tr`Back to results`}</button><button class="copy-part"></button></div>
    <div class="passage" tabindex="0" hidden></div>
  </div>`);
  const root=panel.querySelector(".chat-history"),get=s=>root.querySelector(s);
  const form=get("form"),words=get("[type=search]"),day=get("[type=date]"),status=get("small");
  const list=get(".matches"),view=get(".passage"),back=get(".back-results"),copy=get(".copy-part");
  const selected=new Map(),lifetime=new AbortController();
  let pending,hit,place=0;
  const current=()=>root.isConnected&&sheet.open;
  chat.addEventListener("historyreset",()=>{if(current())sheet.close();},{signal:lifetime.signal});
  sheet.addEventListener("close",()=>{
    lifetime.abort();pending?.abort();root.remove();
  },{once:true});

  async function load(fields,draw){
    pending?.abort();
    const request=pending=new AbortController(),limit=setTimeout(()=>request.abort(),30000);
    status.textContent=tr`Loading…`;
    try{
      const data=await readChat(target,fields,request.signal);
      if(pending!==request||!current())return;
      status.textContent=data.rows.length?"":tr`Nothing found`;
      draw(data);
    }catch{
      if(request===pending&&current())status.textContent=tr`Read failed. Content unchanged. Reload the page.`;
    }finally{clearTimeout(limit);}
  }

  async function write(text){
    try{await navigator.clipboard.writeText(text);status.textContent=tr`Copied`;}
    catch{
      status.textContent=tr`Copy failed. Original kept. Select the text to copy manually.`;
      const field=add(status,"textarea");
      field.readOnly=true;field.value=text;field.select();
    }
  }
  function count(){
    copy.disabled=!selected.size;
    copy.textContent=tr`Copy selected`+" · "+selected.size;
  }
  // IDs keep conversation order even when two messages have the same time.
  copy.onclick=()=>write([...selected.keys()].sort((a,b)=>a.length-b.length||a.localeCompare(b)).map(k=>selected.get(k)).join("\n\n"));
  function results(){
    selected.clear();
    view.hidden=copy.parentNode.hidden=true;
    view.replaceChildren();
    list.hidden=false;
  }
  back.onclick=()=>{
    pending?.abort();pending=null;status.textContent="";
    results();list.scrollTop=place;hit.focus({preventScroll:true});
  };
  function find(query,pages=[""]){
    return load({...query,before:pages.at(-1)},({rows,before})=>{
      results();
      list.replaceChildren();
      if(pages.length>1)button(list,tr`Newer results`,()=>find(query,pages.slice(0,-1)));
      for(const m of rows){
        const item=button(list,"",()=>{hit=item;place=list.scrollTop;return jump(m.id);});
        item.dataset.id=m.id;
        add(item,"time",formats.exact.format(m.at));
        add(item,"span",m.text);
      }
      if(before)button(list,tr`Older results`,()=>find(query,[...pages,before]));
      list.scrollTop=0;
    });
  }
  form.onsubmit=e=>{
    e.preventDefault();
    words.blur();day.blur();
    return find({find:words.value.trim(),...dayRange(day.value)});
  };

  function jump(id,edge){
    return load({around:id},({rows,earlier,later})=>{
      if(!rows.length)return;
      // The edge row is shared by both windows. Ignore a late page if the reader has moved away.
      const was=edge?.getBoundingClientRect(),box=view.getBoundingClientRect();
      if(was&&(was.bottom<=box.top||was.top>=box.bottom))return;
      view.hidden=copy.parentNode.hidden=false;
      list.hidden=true;back.hidden=!hit;
      view.replaceChildren();count();
      let last,first,anchor,tail;
      if(earlier)button(view,tr`Load earlier messages ↑`,()=>jump(rows[0].id,first));
      for(const m of rows){
        const heading=date.format(m.at);
        if(heading!==last)add(view,"h3",heading);
        last=heading;
        const item=add(view,"article");
        first??=item;tail=item;
        if(m.id===id)anchor=item;
        if(m.id===(hit?.dataset.id||around))item.className="found";
        const who=m.by==="hub"?"Hub":m.role==="owner"?tr`You`:m.by||"AI";
        const head=add(item,"div"),label=add(head,"label"),check=add(label,"input");
        check.type="checkbox";check.checked=selected.has(m.id);
        label.append(who+" · "+formats.time.format(m.at)+(m.final===false&&!m.open&&!m.notice?" · "+tr`Steps`:""));
        button(head,tr`Copy message link`,()=>write(location.origin+location.pathname+"#chat/"+target+"/"+m.id));
        const text=m.said?m.said+"\n"+tr`Sent`+" · "+m.text:m.text;
        add(item,"p",text);
        check.onchange=()=>{
          if(check.checked)selected.set(m.id,formats.exact.format(m.at)+" · "+who+"\n"+text);
          else selected.delete(m.id);
          count();
        };
      }
      if(later)button(view,tr`Load later messages ↓`,()=>jump(rows.at(-1).id,tail));
      view.scrollTop+=anchor.getBoundingClientRect().top-(was?.top??view.getBoundingClientRect().top+32);
      view.focus({preventScroll:true});
    });
  }
  if(withFiles)button(root,tr`Load earlier messages with files in chat`,()=>{sheet.close();withFiles();});
  if(around)return jump(around);
  return find({find:"",...dayRange("")});
}
