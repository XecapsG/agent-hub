// The settings: five rows that say how things stand, and one part at a time. What is not opened is not built.
import {devicesRow} from "./devices.js";
import {pictureLine} from "./backgrounds.js";
import {backupLine,backupPart} from "./cloud.js";
import {looksPanel} from "./faces.js";
import {language,tr} from "./lang.js";
import {locksLine,locksView} from "./locks.js";
import {pluginsPanel} from "./plugins.js";
import {promptSwitch,state as sending} from "./prompts.js";
import {rulesLine,rulesPage} from "./rules.js";
import {readingPanel} from "./shown.js";
import {api,esc,fold} from "./ui.js";

// Each language under its own name.
const own={zh:"中文",en:"English"};
// here(): the workspace and the chat that the settings were opened from. settle() keeps what is being written, again(part) loads
// the page once more and comes back to that part. accounts(): the sign-ins in one line. character: the part of the small window.
export function startSettings({here,settle,again,accounts,character,icon,modal,sheet,panel,toast,guarded}){
  const said={};  // The last line of each row stands until the new one is there.
  const loads=word=>settle(word,true);
  const parts={
    language:{name:tr`Language`,sign:"book",line:()=>[own[language],{on:tr`Your words go out in English`,off:tr`Your words go out as they are`}[sending()]].filter(Boolean).join(" · "),draw({chat}){
      const root=document.createElement("section");
      root.id="language";
      root.innerHTML=`<div class="row send-language"><span class="fill">${tr`Page`}</span><div class="look-tabs" role="group" aria-label="${tr`Language`}">${[["zh","zh-CN"],["en","en"]].map(([id,lang])=>
        `<button type="button" data-language="${id}" lang="${lang}" aria-pressed="${id===language}">${own[id]}</button>`).join("")}</div></div>`;
      const reading=readingPanel(chat.id),[mode]=promptSwitch(chat.id);
      if(reading)root.append(reading);
      if(mode){
        const line=document.createElement("div");
        line.className="row send-language";
        line.innerHTML=`<span class="fill">${tr`Message text`}</span>`;
        line.append(mode);
        root.append(line);
      }
      root.onclick=guarded(async e=>{
        const chosen=e.target.dataset.language;
        if(!chosen||chosen===language||!await loads(tr`Switch the language`))return;
        try{localStorage.setItem(document.documentElement.dataset.hub+"-language",chosen);}catch{toast(tr`Browser cannot save this choice. Language unchanged. Check site storage settings.`);return;}
        again("language");
      });
      return [root,fold(tr`More`,()=>pluginsPanel(loads,()=>again("language")))];
    }},
    appearance:{name:tr`Appearance`,sign:"brush",line:({space})=>pictureLine(space),draw:({space,title,chat})=>[looksPanel(space,title,chat,()=>character(chat.id))]},
    access:{name:tr`Access`,sign:"key",line:locksLine,draw(place,project){
      const row=document.createElement("button");
      Object.assign(row,{type:"button",className:"option st-row"});
      row.dataset.go="accounts";
      row.innerHTML=`<span class="fill"><b>${tr`AI accounts`}</b><small>${esc(accounts())}</small></span>${icon("right")}`;
      return [locksView(project,{sheet,toast,guarded}),row,...devicesRow()];
    }},
    rules:{name:tr`Rules`,sign:"list",line:rulesLine,draw({space},project){
      const root=document.createElement("div");
      const load=async(whose="host")=>root.replaceChildren(rulesPage(await api("rules"),load,toast,whose||"host"));
      root.textContent=tr`Loading…`;
      load(project||space).catch(error=>{root.textContent=error.message;});
      return [root];
    }},
    backup:{name:tr`Backup`,sign:"archive",line:backupLine,draw:backupPart}
  };
  function show(key,line){
    said[key]=line;
    const el=panel.querySelector(`#settings [data-part="${key}"] small`);
    if(!el)return;
    el.textContent=line.text??line;
    el.toggleAttribute("data-wrong",!!line.wrong);
  }
  function first(from=""){
    const place=here();
    modal(tr`Settings`,`<nav id="settings">${Object.entries(parts).map(([key,{name,sign}])=>
      `<button type="button" class="option st-row" data-part="${key}">${icon(sign)}<span class="fill"><b>${name}</b><small>…</small></span>${icon("right")}</button>`).join("")}</nav>`);
    for(const row of panel.querySelectorAll("[data-part]"))row.onclick=()=>open(row.dataset.part);
    for(const [key,{line}] of Object.entries(parts)){
      if(said[key])show(key,said[key]);
      const now=line(place);
      if(now instanceof Promise)now.then(found=>show(key,found),()=>show(key,tr`No reading. Tap to look`));
      else show(key,now);
    }
    panel.querySelector(`[data-part="${from}"]`)?.focus({preventScroll:true});
  }
  // `project`: whose locks or rules come first.
  function open(part="",project=""){
    if(!parts[part])return first();
    const root=document.createElement("div");
    modal(parts[part].name,"",()=>first(part));
    root.id="settings";
    root.dataset.open=part;
    panel.append(root);
    root.append(...parts[part].draw(here(),project));
    panel.scrollTop=0;
  }
  return open;
}
