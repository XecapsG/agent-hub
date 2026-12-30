import {called,downloadName,formats,many,say,tr} from "./lang.js";
import {readable,uploads} from "./uploads.js";

// Build nodes from a narrow link grammar. Never evaluate chat HTML or load a remote image.
function linkNode(label,raw){
  if(!/^https?:\/\/[^/]/i.test(raw) || /[\\\x00-\x20\x7f]/.test(raw))return null;
  let url;
  try{url=new URL(raw);}catch{return null;}
  if(!/^https?:$/.test(url.protocol) || url.username || url.password)return null;
  const a=document.createElement("a");
  a.textContent=label;
  a.href=url.href;
  a.target="_blank";
  a.rel="noopener noreferrer";
  a.title=url.hostname;
  return a;
}
export function attachment(file,open,label,thumbs){
  const b=document.createElement("button");
  b.type="button";
  b.className="linked-file";
  b.append(file.image&&thumbs?thumbs.tiny(file,"▧"):file.image?"▧ ":"▤ ",called(label||file.name)+(file.size?" · "+readable(file.size):""));
  const delivery={text:tr`Text included in message`,size:tr`Text limit reached. File saved. Text not shared. Shorten the text.`,sensitive:tr`Possible private information. File saved. Text not shared. Check the contents.`,
    format:tr`Unsupported format. File saved. Text not shared. Use plain text.`,missing:tr`File unavailable. Text omitted. Check the file location.`};
  if(file.upload&&Object.hasOwn(delivery,file.delivery))b.append(" · "+delivery[file.delivery]);
  b.title=called(file.name);
  b.onclick=()=>open(file);
  return b;
}
// The arrows of the large picture go through all pictures of the message, in the order of the text.
function opening(file,label,ctx){
  if(!ctx.shown.some(p=>p.file===file))ctx.shown.push({file,label});
  return ()=>ctx.open(file,ctx.shown);
}
const PICTURE=/!\[([^\]\n]{0,512})\]\(([^\s()]+(?:\([^\s()]*\)[^\s()]*)*)\)/g;
// A line that holds pictures of this message and nothing else.
function onlyPictures(line,ctx){
  if(!ctx.thumbs || line.replace(PICTURE,"").trim())return null;
  const found=[...line.matchAll(PICTURE)].map(([,label,dest])=>[ctx.files.find(f=>f.link===dest && f.image),label]);
  return found.length && found.every(([file])=>file)?found:null;
}
// A picture or a player inside a sentence stands between the words, not on their ground.
const BLOCK=":is(.chat-picture,.chat-player)";
function apart(said){
  const parts=[[]];
  for(const node of [...said.childNodes])if(node.nodeType===1&&node.matches(BLOCK))parts.push(node,[]);else parts.at(-1).push(node);
  const empty=node=>node&&(node.nodeName==="BR"||node.nodeType===3&&!node.data.trim());
  said.replaceWith(...parts.flatMap(part=>{
    if(!Array.isArray(part))return [part];
    while(empty(part[0]))part.shift();
    while(empty(part.at(-1)))part.pop();
    return part.length?[words(...part)]:[];
  }));
}
function gallery(found,ctx){
  return ctx.thumbs.row(found.map(([file,label])=>{ctx.used.add(file.key);return [file,label,opening(file,label,ctx)];}));
}

// Inline marks: code, links, bold and bare addresses. Bold may touch Chinese text on either side.
const INLINE=/(`+)([^`]|[^`][\s\S]*?[^`])\1(?!`)|!?\[([^\]\n]{0,512})\]\(([^\s()]+(?:\([^\s()]*\)[^\s()]*)*)\)|([\w)]\*\*(?=[+-]?\.?\d))|\*\*(?=\S)([\s\S]*?\S)\*\*|https?:\/\/[^\s<>"'`*|\u3000-\u303f\uff00-\uff65]+/gi;
const element=(tag,...children)=>{const el=document.createElement(tag);el.append(...children);return el;};
// Words that lie on the wallpaper. The style gives each of their lines a soft ground of its own.
export const words=(...children)=>{const el=element("span",...children);el.className="words";return el;};
function inline(text,ctx){
  const result=document.createDocumentFragment();
  let start=0;
  for(const match of text.matchAll(INLINE)){
    const [whole,ticks,code,label,dest,power,bold]=match;
    let node,size=whole.length;
    if(ticks)node=element("code",code.startsWith(" ") && code.endsWith(" ") && code.trim()?code.slice(1,-1):code);
    else if(power)continue; // Numeric powers such as x**2 + y**2.
    else if(bold!==undefined)node=element("strong",inline(bold,ctx));
    else{
      let raw=dest||whole.replace(/[.,;:!?\]]+$/,"");
      if(!dest && raw.endsWith(")")){
        let balance=0;
        for(const c of raw)balance+=c==="("?1:c===")"?-1:0;
        while(balance<0 && raw.endsWith(")")){raw=raw.slice(0,-1);balance++;}
      }
      const file=ctx.files.find(f=>f.link===raw);
      // With or without the mark of a picture. A second link to the same file is only its name: one player cannot stand twice.
      node=!file?linkNode(label||raw,raw):file.play && ctx.thumbs?ctx.used.has(file.key)?document.createTextNode(label||file.name):ctx.thumbs.player(file,label):!file.image || !ctx.thumbs?attachment(file,ctx.open,label):
        whole[0]==="!"?ctx.thumbs.tile(file,label,opening(file,label,ctx)):attachment(file,opening(file,label,ctx),label,ctx.thumbs);
      if(!node)continue;
      if(file)ctx.used.add(file.key);
      if(!dest)size=raw.length;
    }
    result.append(text.slice(start,match.index),node);
    start=match.index+size;
  }
  result.append(text.slice(start));
  return result;
}
const FENCE=/^(\s*)(`{3,}(?=[^`]*$)|~{3,})/;
const ITEM=/^(\s*)([-*+•]|\d{1,3}[.)\u3001])\s+(.*)$/;
const RULE=/^\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?$/;
function cellsOf(line){
  // A bar inside code or after a backslash is text.
  const cells=[""];
  let code="";
  for(const part of line.trim().replace(/^\|/,"").replace(/(^|[^\\])\|$/,"$1").split(/(\\\||`+|\|)/)){
    if(part.startsWith("`"))code=code===part?"":code||part;
    if(part==="|" && !code)cells.push("");
    else cells[cells.length-1]+=part==="\\|"?"|":part;
  }
  return cells.map(c=>c.trim());
}
// How many lines stand between the heads of a table and its first row: 1 with the line of dashes, 0 without it, and -1 for no table.
// Without the dashes it takes rows of the same width that begin with a bar or have three cells, or three such rows.
function tableAt(lines,i){
  const line=lines[i],after=lines[i+1];
  if(!line.includes("|")||!after)return -1;
  const wide=cellsOf(line).length;
  if(wide<2)return -1;
  if(after.includes("-")&&RULE.test(after.trim()))return 1;
  const same=n=>!!lines[n]?.includes("|")&&cellsOf(lines[n]).length===wide;
  return same(i+1)&&(wide>2||line.trim()[0]==="|"&&after.trim()[0]==="|"||same(i+2))?0:-1;
}
function list(lines,ctx){
  const root=document.createDocumentFragment(),stack=[];
  for(const [line,block] of lines){
    const match=line.match(ITEM);
    if(!match){
      stack.at(-1)?.said.append(element("br"),inline(line.trim(),ctx));
      continue;
    }
    const depth=match[1].replace(/\t/g,"    ").length,number=parseInt(match[2],10),kind=Number.isNaN(number)?"UL":"OL";
    while(stack.length && (depth<stack.at(-1).depth || depth===stack.at(-1).depth && stack.at(-1).el.nodeName!==kind))stack.pop();
    let level=stack.at(-1);
    if(!level || depth>level.depth){
      const el=document.createElement(kind);
      if(kind==="OL" && number!==1)el.start=number;
      (level?level.item:root).append(el);
      stack.push(level={depth,el});
    }
    level.item=element("li",block||words(inline(match[3],ctx)));
    level.said=block?level.item:level.item.firstElementChild;
    level.el.append(level.item);
  }
  return root;
}
// Build nodes only. Unknown marks stay as the text they are.
export function richText(body,text,files,open,format=true,thumbs=null){
  const result=document.createDocumentFragment(),ctx={files,open,thumbs,used:new Set(),shown:[]};
  if(!format)result.append(words(inline(text,ctx)));
  else{
    const lines=text.replace(/\r\n?/g,"\n").split("\n");
    let plain=[];
    const alone=line=>onlyPictures(line.replace(ITEM,"$3"),ctx);
    const flush=()=>{
      if(!plain.length)return;
      result.append(element("p",words(...plain.flatMap((line,i)=>[...(i?[element("br")]:[]),inline(line,ctx)]))));
      plain=[];
    };
    let i;
    function readCode(fence,indent){
      const code=[];
      while(++i<lines.length){
        const end=lines[i].trim();
        if(end.startsWith(fence[2]) && /^(`+|~+)$/.test(end))break;
        code.push(lines[i].startsWith(indent)?lines[i].slice(indent.length):lines[i]);
      }
      return element("pre",element("code",code.join("\n")));
    }
    for(i=0;i<lines.length;i++){
      const line=lines[i],pictures=alone(line),fence=line.match(FENCE),head=line.match(/^\s{0,3}(#{1,6})\s+(.*)$/s);
      if(pictures){
        flush();
        // Lines of pictures that follow each other, with or without blank lines, make one row.
        for(let n=i+1;n<lines.length;n++){
          const more=alone(lines[n]);
          if(more){pictures.push(...more);i=n;}
          else if(lines[n].trim())break;
        }
        result.append(gallery(pictures,ctx));
      }else if(fence){
        flush();
        result.append(readCode(fence,fence[1]));
      }else if(head){
        flush();
        result.append(element(head[1].length<3?"h3":"h4",words(inline(head[2].trimEnd().replace(/(\S)\s+#+$/,"$1"),ctx))));
      }else if(tableAt(lines,i)>=0){
        flush();
        const heads=cellsOf(line),rows=element("tbody");
        for(i+=tableAt(lines,i);lines[i+1]?.includes("|") && lines[i+1].trim();i++){
          const cells=cellsOf(lines[i+1]);
          while(cells.length<heads.length)cells.push("");
          rows.append(element("tr",...cells.map(cell=>element("td",inline(cell,ctx)))));
        }
        const box=element("div",element("table",element("thead",element("tr",...heads.map(h=>element("th",inline(h,ctx))))),rows));
        box.className="chat-table";
        box.tabIndex=0;
        result.append(box);
      }else if(ITEM.test(line)){
        flush();
        const take=item=>{
          const body=item.match(ITEM)?.[3],start=body?.match(FENCE);
          return [item,start&&readCode(start," ".repeat(item.length-body.length))];
        };
        const items=[take(line)];
        // An indented line continues its item. A blank line only separates items.
        while(i+1<lines.length && (ITEM.test(lines[i+1]) || /^\s{2,}\S/.test(lines[i+1]) && !FENCE.test(lines[i+1]) || !lines[i+1].trim() && ITEM.test(lines[i+2]||""))){
          if(lines[++i].trim())items.push(take(lines[i]));
        }
        result.append(list(items,ctx));
      }else if(/^\s*>/.test(line)){
        flush();
        const quote=[line];
        while(/^\s*>/.test(lines[i+1]||""))quote.push(lines[++i]);
        result.append(element("blockquote",words(...quote.flatMap((q,n)=>[...(n?[element("br")]:[]),inline(q.replace(/^\s*>\s?/,""),ctx)]))));
      }else if(/^\s*([-*_])(\s*\1){2,}\s*$/.test(line)){flush();result.append(element("hr"));}
      else if(!line.trim())flush();
      else plain.push(line);
    }
    flush();
  }
  for(const said of result.querySelectorAll(".words"))if(said.querySelector(":scope>"+BLOCK))apart(said);
  const rest=files.filter(f=>!ctx.used.has(f.key)),drawn=thumbs?rest.filter(f=>f.image):[];
  if(drawn.length)result.append(gallery(drawn.map(f=>[f,""]),ctx));
  for(const file of rest)if(!drawn.includes(file))result.append(" ",file.play&&thumbs?thumbs.player(file,""):attachment(file,open));
  body.classList.toggle("formatted",format);
  body.replaceChildren(result);
}

export async function preview(file,request){
  const dialog=document.createElement("dialog"),head=document.createElement("div");
  dialog.className="media-preview";
  head.className="row";
  const title=document.createElement("strong"),close=document.createElement("button");
  title.textContent=called(file.name);
  close.textContent=tr`Close`;
  close.onclick=()=>dialog.close();
  head.append(title,close);
  const content=document.createElement("div");
  content.textContent=tr`Loading…`;
  dialog.append(head,content);
  document.body.append(dialog);
  const cancel=new AbortController();
  let url;
  dialog.onclose=()=>{cancel.abort();if(url)URL.revokeObjectURL(url);dialog.remove();};
  dialog.showModal();
  try{
    const data=await request(cancel.signal);
    if(!dialog.open)return;
    const mime=data?.type?.split(";")[0];
    if(!data?.size || !["image/png","image/jpeg","image/webp","text/plain","application/octet-stream"].includes(mime)){
      content.textContent=say(data?.error,tr`Attachment unavailable. Contents not shown. Reload the page.`);return;
    }
    url=URL.createObjectURL(data);
    const save=document.createElement("a");
    save.href=url;
    save.download=downloadName(file.name)+(file.link||file.upload?"":"."+mime.split("/")[1]);
    save.textContent=tr`Download`;
    head.insertBefore(save,close);
    if(mime==="application/octet-stream")content.textContent=tr`Format unsupported. No preview. Download to view.`;
    else if(mime==="text/plain"){
      const pre=document.createElement("pre");
      pre.textContent=await data.text();
      content.replaceChildren(pre);
    }else{
      const img=new Image();
      img.alt=called(file.name);
      img.src=url;
      content.replaceChildren(img);
    }
  }catch{content.textContent=tr`Attachment unavailable. Contents not shown. Reload the page.`;}
}

const MAX=3*1024*1024;
let webp=true;
function read(blob,original){
  return new Promise((resolve,reject)=>{
    const reader=new FileReader();
    reader.onload=()=>resolve({value:reader.result,size:blob.size,url:URL.createObjectURL(blob),original});
    reader.onerror=()=>reject(Error(tr`Image unreadable. Not added. Select the image again.`));
    reader.readAsDataURL(blob);
  });
}
// Some phones can make lossless WebP at quality 1. Check the result, including alpha,
// against the owner's chosen review size. Never use a larger or changed version.
async function compact(canvas,ctx,png,room){
  if(!webp||!globalThis.createImageBitmap||!png||png.size<16384)return png;
  let image;
  try{
    const smaller=await new Promise(done=>canvas.toBlob(done,"image/webp",1));
    if(smaller?.type!=="image/webp"||smaller.size>room||smaller.size>=png.size)return png;
    image=await createImageBitmap(smaller);
    const {width,height}=canvas;
    if(image.width!==width||image.height!==height)return png;
    const pixels=()=>new Uint32Array(ctx.getImageData(0,0,width,height).data.buffer);
    const before=pixels();
    ctx.clearRect(0,0,width,height);
    ctx.drawImage(image,0,0);
    const after=pixels();
    for(let i=0;i<before.length;i++)if(before[i]!==after[i])return png;
    return smaller;
  }catch{return png;}
  finally{image?.close();}
}
async function prepare(file,room,original,edge){
  if(!["image/png","image/jpeg","image/webp"].includes(file.type) || file.size>20*1024*1024){
    throw Error(tr`Invalid image size or format. Not added. Choose a PNG, JPEG or WebP image up to 20 MiB.`);
  }
  const image=new Image(),src=URL.createObjectURL(file);
  image.src=src;
  try{
    await image.decode();
    if(original){
      if(file.size>room)throw Error(tr`Originals exceed 3 MiB in total. Nothing sent. Choose fewer images.`);
      return {...await read(file,true),width:image.naturalWidth,height:image.naturalHeight};
    }
    const canvas=document.createElement("canvas");
    const ratio=Math.min(1,edge/Math.max(image.naturalWidth,image.naturalHeight));
    for(let n=0;n<2;n++){
      canvas.width=Math.max(1,Math.round(image.naturalWidth*ratio));
      canvas.height=Math.max(1,Math.round(image.naturalHeight*ratio));
      const ctx=canvas.getContext("2d");
      ctx.imageSmoothingQuality="high";
      ctx.drawImage(image,0,0,canvas.width,canvas.height);
      const format=n===0 && file.type==="image/png"?"image/png":webp?"image/webp":"image/jpeg",quality=n===0 ? .92 : .84;
      const white=()=>{ctx.globalCompositeOperation="destination-over";ctx.fillStyle="#fff";ctx.fillRect(0,0,canvas.width,canvas.height);};
      if(format==="image/jpeg")white();
      let blob=await new Promise(resolve=>canvas.toBlob(resolve,format,quality));
      if(format==="image/png")blob=await compact(canvas,ctx,blob,room);
      if(format==="image/webp" && blob?.type!=="image/webp"){
        // WebKit on iOS ignores quality and returns lossless PNG for image/webp.
        webp=false;
        white();
        blob=await new Promise(resolve=>canvas.toBlob(resolve,"image/jpeg",quality));
      }
      if(blob && blob.size<=room){
        return {...await read(blob,false),width:canvas.width,height:canvas.height};
      }
    }
    throw Error(tr`Current resolution exceeds 3 MiB. Nothing sent. Choose a smaller size.`);
  }finally{URL.revokeObjectURL(src);}
}

// Keep receipts only for this composer in this page. Never share them across
// controllers. A failure, unconfirmed delivery or a changed rendition is a miss.
async function digest(file){
  if(!globalThis.crypto?.subtle)return null;
  const bytes=await crypto.subtle.digest("SHA-256",await file.arrayBuffer());
  return Array.from(new Uint8Array(bytes),n=>n.toString(16).padStart(2,"0")).join("");
}
// A second tap creates a new File. Names, sizes and dates alone cannot prove a match.
async function identical(a,b){
  if(a===b)return true;
  if(!a.size)return false;
  try{
    const step=512*1024;
    for(let i=0;i<a.size;i+=step){
      const [x,y]=await Promise.all([a,b].map(f=>f.slice(i,i+step).arrayBuffer()));
      if(x.byteLength!==Math.min(step,a.size-i)||y.byteLength!==x.byteLength)return false;
      const first=new Uint8Array(x),other=new Uint8Array(y);
      for(let j=0;j<first.length;j++)if(first[j]!==other[j])return false;
    }
    return true;
  }catch{return false;}
}
async function duplicate(file,files){
  for(const prior of files){
    if(prior.name===file.name&&prior.size===file.size&&await identical(prior,file))return true;
  }
  return false;
}
const RASTER=["image/png","image/jpeg","image/webp"];
export function picker(form,zone,hint,controls,transfer,whom=tr`Controller`){
  const choose=form.querySelector(".choose-image"),input=form.querySelector("input[type=file]");
  const tray=form.querySelector(".attachment-tray"),original=form.querySelector(".original input");
  const scale=form.querySelector(".review-scale"),mode=form.querySelector(".review-mode");
  const receipts=new Map();
  let items=[],loading=false,enabled=false,locked=true;
  const restored=new WeakMap();
  const others=uploads(transfer,()=>render(),form.querySelector(".upload-errors"));
  let edge=512,raw=false;
  // `coming`: files that are being prepared. `later`: what came while nothing could be added. `gone`: names of what this browser did not
  // keep or cannot read. `awaited`: names of a stored draft whose files are still being read. A message waits for all of them, see settled().
  let coming=[],later=[],gone=[],awaited=[],refused="";
  const waiters=[],unready=()=>!!awaited.length||loading||others.busy();
  const settle=()=>{if(!unready()&&!(enabled&&later.length))for(const done of waiters.splice(0))done();};
  function slip(file,note,drop){
    const box=document.createElement("div"),name=document.createElement("b"),line=document.createElement("small"),remove=document.createElement("button");
    box.className="picked-file";
    name.textContent=name.title=file.name;
    line.textContent=note;
    remove.type="button";
    remove.textContent="×";
    remove.setAttribute("aria-label",tr`Remove ${file.name}`);
    remove.onclick=()=>{drop();render();};
    box.append(name,line,...drop?[remove]:[]);
    return box;
  }
  const undecided=()=>items.some(i=>i.choice==="ask");
  function render(){
    tray.replaceChildren();
    mode.hidden=!items.length;
    for(const item of items){
      const row=document.createElement("div"),button=document.createElement("button"),img=new Image();
      row.className="picked-image";
      button.type="button";
      button.title=tr`Remove this picture`;
      img.alt=tr`Picture to send`;
      img.src=item.url;
      const size=item.width+"×"+item.height;
      button.append(img,(item.original?(tr`Original`+" "):"")+size+" · "+Math.ceil(item.size/1024)+" KB ×");
      button.onclick=()=>{
        if(locked || loading)return;
        URL.revokeObjectURL(item.url);
        items=items.filter(i=>i!==item);
        if(!items.length)resetMode();
        render();
      };
      row.append(button);
      if(item.prior){
        const label=document.createElement("small");
        label.textContent=(tr`Already sent in this chat`+" · "+item.prior);
        row.append(label);
        const actions=document.createElement("div");
        for(const [id,title] of [["reference",tr`Refer to it`],["send",tr`Send again`]]){
          const option=document.createElement("button");
          option.type="button";
          option.textContent=title;
          option.setAttribute("aria-pressed",String(item.choice===id));
          option.onclick=()=>{
            if(locked || loading)return;
            item.choice=id;
            render();
            hint(undecided()?tr`Duplicate images unresolved. Nothing sent. Choose how to send the remaining images.`:id==="reference"?
              tr`Only a note pointing to the earlier picture in this chat is sent. Send the original again if details need checking.`:tr`The picture will be sent again.`);
          };
          actions.append(option);
        }
        row.append(actions);
      }
      tray.append(row);
    }
    tray.append(...others.rows(locked),...awaited.map(f=>slip(f,tr`Loading…`)),...later.map(f=>slip(f,tr`Waits to be added`,()=>{later=later.filter(o=>o!==f);})),
      ...gone.map(f=>slip(f,tr`Attachment not kept. Attach it again.`,()=>{gone=gone.filter(o=>o!==f);})));
    controls();
    settle();
  }
  function resetMode(){
    edge=512;raw=false;
    scale.value="512";original.checked=false;
  }
  async function add(files,replace=false){
    if(locked || loading || !enabled){
      if(replace || !files.length)return;
      later.push(...files);
      if(!enabled)hint(tr`Not connected. File waiting. Wait for automatic attachment on reconnect.`);
      return render();
    }
    if(!files.length){raw=original.checked;return;}
    // Small pictures go inside the message. Everything else, and any picture that does not fit, goes as a file.
    const spare=replace?[]:files.filter(f=>restored.get(f)?.uploaded || !RASTER.includes(f.type) || f.size>20*1024*1024);
    files=files.filter(f=>!spare.includes(f));
    loading=true;
    coming=[...files,...spare];
    controls();
    if(files.length)hint(tr`Preparing pictures…`);
    const prepared=[],lost=[];
    const nextRaw=original.checked,nextEdge=Number(scale.value);
    let duplicates=0,repeated=0;
    try{
      const keep=replace?[]:items;
      let room=MAX-keep.reduce((sum,i)=>sum+i.size,0);
      let position=0;
      for(const file of files){
        if(files.length>1)hint(tr`Preparing pictures…`+" "+(++position)+"/"+files.length);
        // A picture already uploaded as a file stays there even if a preview slot opens.
        if(!replace&&await duplicate(file,[...others.list(),...spare])){repeated++;continue;}
        const saved=!replace&&restored.get(file);
        let sha;
        try{sha=await digest(file);}
        catch(err){
          if(replace)throw err;
          lost.push(saved?file:{name:file.name,size:file.size});
          continue;
        }
        const key=sha?sha+":"+(nextRaw?"original":nextEdge):null;
        if(key && [...keep,...prepared].some(i=>i.key===key)){duplicates++;continue;}
        let item;
        try{
          if(keep.length+prepared.length>=4)throw Error(tr`Too many images. Nothing sent. Choose up to 4 distinct images.`);
          item=await prepare(file,room,nextRaw,nextEdge);
        }catch(err){
          if(replace)throw err;
          // A saved preview must never turn into an original upload on reload.
          // Keep its file locally for another try, with Send blocked.
          if(saved)lost.push(file);
          else spare.push(file);
          continue;
        }
        const prior=saved?.prior||(key?receipts.get(key):null);
        prepared.push({...item,key,prior,file,choice:saved?.choice||(prior?"ask":"send")});
        room-=item.size;
      }
      if(replace)for(const old of items)URL.revokeObjectURL(old.url);
      items=[...keep,...prepared];
      raw=nextRaw;edge=nextEdge;
      const unique=[];
      for(const file of spare){
        if(await duplicate(file,[...others.list(),...unique]))repeated++;
        else unique.push(file);
      }
      const problem=unique.length?others.add(unique):"";
      if(problem)refused=problem;
      // Only a fresh pick can replace a missing file, once per file actually added.
      if(!replace&&gone.length)for(const file of new Set(coming)){
        if(restored.has(file)||!prepared.some(i=>i.file===file)&&!others.list().includes(file))continue;
        const index=gone.findIndex(g=>g.name===file.name&&g.size===file.size);
        if(index>=0)gone.splice(index,1);
      }
      gone.push(...lost);
      const notes=[problem];
      if(lost.length)notes.push(tr`Attachment unreadable. Nothing sent. Attach the file again.`);
      if(repeated)notes.push(tr`Merged ${repeated} duplicate ${many(repeated,"file","files")}.`);
      if(duplicates)notes.push(tr`${duplicates} repeated ${many(duplicates,"picture was","pictures were")} merged.`);
      if(files.length&&!globalThis.crypto?.subtle)notes.push(tr`Browser cannot check duplicates. Repeats may remain. Check the images.`);
      if(undecided())notes.push(tr`This chat already has the same picture. Refer to it or send it again.`);
      const added=unique.filter(f=>others.list().includes(f));
      const extra=added.some(f=>RASTER.includes(f.type)),heic=added.some(f=>/\.hei[cf]$/i.test(f.name)||/^image\/hei[cf]/.test(f.type));
      if(extra)notes.push(tr`Up to 4 pictures fit in a message, 3 MiB in all. Other pictures upload as original files and may include camera data.`);
      if(heic)notes.push(tr`HEIC and HEIF upload as original files and may include camera data. No preview here.`);
      if(added.length&&!extra&&!heic)notes.push(tr`Files go to your server as they are. ${whom} sees them only after you send.`);
      if(prepared.length&&!added.length&&!undecided())notes.push(raw?tr`The original is kept, with any camera data.`:
        tr`Pictures are scaled down to ${edge} pixels on the longest side. For small print, choose a larger size above.`);
      hint(notes.filter(Boolean).join(" "));
    }catch(e){
      for(const item of prepared)URL.revokeObjectURL(item.url);
      original.checked=raw;
      scale.value=String(edge);
      hint(e.name==="Error"?e.message:tr`Image cannot open. Not added. Choose another image.`);
    }finally{loading=false;coming=[];render();}
  }
  original.onchange=scale.onchange=()=>add(items.map(i=>i.file),true);
  input.onchange=()=>{const files=[...input.files];input.value="";return add(files);};
  choose.onclick=()=>input.click();
  form.addEventListener("paste",e=>{
    const files=[...e.clipboardData.files];
    if(files.length){e.preventDefault();add(files);}
  });
  zone.addEventListener("dragover",e=>{
    if(!e.dataTransfer.types.includes("Files"))return;
    e.preventDefault();
    form.dataset.drop="";
  });
  zone.addEventListener("dragleave",e=>{if(!zone.contains(e.relatedTarget))delete form.dataset.drop;});
  zone.addEventListener("drop",e=>{
    delete form.dataset.drop;
    if(!e.dataTransfer.types.includes("Files"))return;
    // Always handled here, or the browser would leave the page and open the file.
    e.preventDefault();
    add([...e.dataTransfer.files]);
  });
  return {
    update(available,busy){
      enabled=available;
      locked=busy;
      original.disabled=!enabled || busy || loading;
      scale.disabled=original.disabled || raw;
      choose.disabled=!enabled || busy || loading;
      for(const b of tray.querySelectorAll("button"))b.disabled=busy||loading;
      if(enabled && !locked && !loading && later.length)queueMicrotask(()=>add(later.splice(0)));
      settle();
    },
    choose:()=>{if(!choose.disabled)input.click();},
    loading:()=>loading||!others.ready(),undecided,
    has:()=>!!(items.length||coming.length||awaited.length||later.length||gone.length)||others.has(),
    // Before sending: what is still being read or added, and whether everything in the tray can go out.
    pending:()=>unready()||!!later.length,
    // A reference to an earlier picture must never turn into a new upload on reload.
    canReload:()=>!unready()&&items.every(i=>i.choice==="send"),
    whole:()=>!unready()&&!later.length&&!gone.length&&others.ready(),
    // Resolves when nothing is on its way any more, with the reason why a file was left out, if any was.
    async settled(){refused="";await new Promise(done=>{waiters.push(done);settle();});return refused;},
    pick:others.pick,
    describe(file){
      const item=items.find(i=>i.file===file);
      if(item)return item.prior?{prior:item.prior,choice:item.choice}:{};
      if(others.list().includes(file))return {uploaded:true};
      return restored.get(file);
    },
    remember(file,info){restored.set(file,info);others.remember(file,info.pick);},
    files:()=>others.ids(),
    reupload:others.reupload,
    values:()=>items.filter(i=>i.choice==="send").map(i=>i.value),
    references:()=>items.filter(i=>i.choice==="reference").map(i=>
      tr`See ${i.prior} in this chat (${i.width}×${i.height}). If you cannot see it, please ask me to send it again.`),
    forget(){receipts.clear();others.stop();},
    // For the draft: every file that is not sent yet, and how the pictures are to be made.
    list:()=>[...new Set([...items.map(i=>i.file),...others.list(),...coming,...awaited,...later,...gone])],
    look:()=>({raw:original.checked,edge:Number(scale.value)}),
    expect(files,look){
      if(look){original.checked=look.raw;scale.value=String(look.edge);}
      awaited=files;
      render();
    },
    restore(files,missing){
      awaited=[];
      for(const file of files)if(!restored.has(file))restored.set(file,{});
      later.push(...files);gone.push(...missing);
      render();
    },
    accepted(){
      const when=formats.exact.format(new Date());
      let index=0;
      for(const item of items){
        if(item.choice==="send"){
          index++;
          if(item.key){
            receipts.delete(item.key);
            receipts.set(item.key,tr`picture ${index} of ${when}`);
            if(receipts.size>64)receipts.delete(receipts.keys().next().value);
          }
        }
        URL.revokeObjectURL(item.url);
      }
      items=[];gone=[];others.clear();resetMode();render();
    }
  };
}
