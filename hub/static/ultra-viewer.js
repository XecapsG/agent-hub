import {tr} from "./lang.js";
import {esc,opt} from "./ui.js";
import {sayThis} from "./floating.js";
import {toRead} from "./shown.js";

// The list and preview share no request path. A missing thumbnail stays missing.
const lifetimes=new WeakMap();
function lifetime(root){
  dispose(root);
  const abort=new AbortController(),urls=new Set(),clean=[];
  const op={signal:abort.signal,clean,url(blob){const path=URL.createObjectURL(blob);urls.add(path);return path;},
    close(){abort.abort();for(const fn of clean)fn();for(const path of urls)URL.revokeObjectURL(path);}};
  lifetimes.set(root,op);
  return op;
}
export function dispose(root){
  for(const node of [root,...root.querySelectorAll("[data-live]")]){
    lifetimes.get(node)?.close();lifetimes.delete(node);
  }
}
export function thumbnails(root,post){
  root.dataset.live="";
  const live=lifetime(root);
  const seen=new Map();
  const observer=new IntersectionObserver(entries=>{
    for(const row of entries){
      if(!row.isIntersecting||live.signal.aborted)continue;
      const node=row.target,key=node.dataset.thumb;
      observer.unobserve(node);
      if(!seen.has(key)){
        const [s,id,pin]=key.split("/");
        seen.set(key,post(s,{action:"thumb",id,pin},"task",live.signal).then(blob=>{
          if(live.signal.aborted||!(blob instanceof Blob))throw Error();
          return live.url(blob);
        }));
      }
      seen.get(key).then(url=>{
        if(live.signal.aborted)return;
        const img=new Image();img.alt=tr`Quick look thumbnail`;img.src=url;node.replaceChildren(img);
      }).catch(()=>{if(!live.signal.aborted)node.textContent=tr`Thumbnail unavailable. Nothing shown. Reload later.`;});
    }
  });
  live.clean.push(()=>observer.disconnect());
  for(const node of root.querySelectorAll("[data-thumb]"))observer.observe(node);
}

// Embedded, uncompressed GLB mesh preview only. Never follow external resources.
function modelView(canvas,bytes,scope){
  const raw=new DataView(bytes),n=raw.getUint32(12,true);
  if(n>16*1024*1024||n+28>bytes.byteLength||raw.getUint32(16,true)!==0x4e4f534a)throw Error();
  const doc=JSON.parse(new TextDecoder().decode(new Uint8Array(bytes,20,n)));
  if(doc.buffers.length!==1||doc.buffers[0].uri||raw.getUint32(24+n,true)!==0x004e4942)throw Error();
  const gl=canvas.getContext("webgl2",{antialias:true});
  if(!gl)throw new Error(tr`Browser graphics disabled. No preview. Check graphics settings.`);
  scope.clean.push(()=>gl.getExtension("WEBGL_lose_context")?.loseContext());
  const program=gl.createProgram();
  function shader(type,code){
    const obj=gl.createShader(type);
    gl.shaderSource(obj,"#version 300 es\n"+code);gl.compileShader(obj);
    if(!gl.getShaderParameter(obj,gl.COMPILE_STATUS))throw Error();
    gl.attachShader(program,obj);gl.deleteShader(obj);
  }
  shader(gl.VERTEX_SHADER,`in vec3 p;uniform vec4 bounds;uniform vec2 angles;out vec3 v;
    void main(){vec3 q=(p-bounds.xyz)*bounds.w;
    vec2 c=cos(angles),s=sin(angles);v=vec3(q.x*c.x+q.z*s.x,q.y,q.z*c.x-q.x*s.x);
    v.yz=mat2(c.y,s.y,-s.y,c.y)*v.yz;gl_Position=vec4(v.xy,-v.z*.3,1.); }`);
  shader(gl.FRAGMENT_SHADER,`precision highp float;in vec3 v;out vec4 color;
    void main(){vec3 n=normalize(cross(dFdx(v),dFdy(v)));color=vec4(vec3(.68,.78,.92)*(.35+.65*abs(dot(n,normalize(vec3(.45,.7,.93))))),1.);}`);
  gl.linkProgram(program);if(!gl.getProgramParameter(program,gl.LINK_STATUS))throw Error();
  gl.useProgram(program);gl.enable(gl.DEPTH_TEST);
  const primitives=doc.meshes.flatMap(m=>m.primitives);
  let count=0;
  const lo=[Infinity,Infinity,Infinity],hi=[-Infinity,-Infinity,-Infinity],base=n+28;
  function binding(index,target){
    const a=doc.accessors[index],b=doc.bufferViews[a.bufferView];
    const step=({5121:1,5123:2,5125:4,5126:4})[a.componentType];
    const width=target===gl.ARRAY_BUFFER?12:step;
    const length=(a.count-1)*(b.byteStride||width)+width;
    const offset=(b.byteOffset||0)+(a.byteOffset||0);
    if(!step||a.sparse||b.buffer!==0||offset<0||length<1||length>b.byteLength||
       base+offset+length>bytes.byteLength||a.count>24000000||(count+=length)>450000000)throw Error();
    gl.bindBuffer(target,gl.createBuffer());
    gl.bufferData(target,new Uint8Array(bytes,base+offset,length),gl.STATIC_DRAW);
    return {...a,stride:b.byteStride||0};
  }
  const draw=primitives.map(p=>{
    if((p.mode??4)!==4||p.extensions?.KHR_draco_mesh_compression)throw Error();
    const vao=gl.createVertexArray();gl.bindVertexArray(vao);
    const attr=binding(p.attributes.POSITION,gl.ARRAY_BUFFER);
    if(attr.componentType!==5126||attr.type!=="VEC3")throw Error();
    for(let k=0;k<3;k++){lo[k]=Math.min(lo[k],attr.min[k]);hi[k]=Math.max(hi[k],attr.max[k]);}
    const pos=gl.getAttribLocation(program,"p");
    gl.enableVertexAttribArray(pos);gl.vertexAttribPointer(pos,3,gl.FLOAT,false,attr.stride,0);
    const idx=p.indices===undefined?null:binding(p.indices,gl.ELEMENT_ARRAY_BUFFER);
    return ()=>{gl.bindVertexArray(vao);if(idx)gl.drawElements(gl.TRIANGLES,idx.count,idx.componentType,0);else gl.drawArrays(gl.TRIANGLES,0,attr.count);};
  });
  const center=hi.map((v,i)=>(lo[i]+v)/2),extent=Math.max(...hi.map((v,i)=>v-lo[i]));
  if(!Number.isFinite(extent)||extent<=0)throw Error();
  let yaw=0,pitch=0,scale=1.6,at=null;
  function paint(){
    gl.clear(gl.COLOR_BUFFER_BIT|gl.DEPTH_BUFFER_BIT);
    gl.uniform4f(gl.getUniformLocation(program,"bounds"),...center,scale/extent);
    gl.uniform2f(gl.getUniformLocation(program,"angles"),yaw,pitch);
    draw.forEach(fn=>fn());
  }
  canvas.onpointerdown=e=>{if(!e.isPrimary||e.button)return;canvas.setPointerCapture(e.pointerId);at={id:e.pointerId,x:e.clientX,y:e.clientY};};
  canvas.onpointermove=e=>{
    if(at&&e.pointerId===at.id&&canvas.hasPointerCapture(e.pointerId)){
      yaw+=(e.clientX-at.x)*.01;pitch+=(e.clientY-at.y)*.01;at.x=e.clientX;at.y=e.clientY;paint();
    }
  };
  canvas.onpointerup=canvas.onpointercancel=canvas.onlostpointercapture=e=>{if(e.pointerId===at?.id)at=null;};
  canvas.onwheel=e=>{e.preventDefault();scale=Math.min(4,Math.max(.4,scale-e.deltaY*.001));paint();};
  paint();
}
export function viewer(t,key,post,review){
  const dialog=document.querySelector("#viewer"),history=t.history.filter(i=>!i.conflict);
  let index=history.findIndex(i=>i.pin===key),slot=0;
  function close(){
    dispose(dialog);dialog.replaceChildren();dialog.onclick=null;
  }
  dialog.onclick=null;
  dialog.onclose=close;
  if(index<0){
    dialog.innerHTML=`<div class="row wrap"><span class="fill">${tr`Versions differ. No preview. Reload the page.`}</span><button id="dismiss">${tr`Close`}</button></div>`;
    dialog.querySelector("#dismiss").onclick=()=>dialog.close();
    dialog.onclick=e=>{if(e.target===dialog)dialog.close();};
    dialog.showModal();return;
  }
  let comparison=Math.max(0,index-1);
  function render(mode){
    const live=lifetime(dialog),item=history[index],older=history[comparison];
    const canReview=review&&item.pin===t.delivery?.pin;
    const select=(id,options,selected)=>`<select id="${id}" aria-label="${id==="slot"?tr`View`:id==="version"?tr`Version`:tr`Compare with`}">${options.map((label,i)=>opt(i,label,i===selected)).join("")}</select>`;
    const options=history.map(h=>h.batch+" · "+h.version);
    dialog.innerHTML=`<div class="row wrap"><b class="fill">${toRead(t.title,t.space)}</b><button id="dismiss">${tr`Close`}</button></div>
      <div class="row wrap">${select("version",options,index)}${select("slot",item.views||[],slot)}
      ${history.length>1?tr`compare with ${select("against",options,comparison)}`:""}</div>
      <div class="row wrap">${[["single",tr`Original`],["pair",tr`Side by side`],["wipe",tr`Slider`],["group",tr`Whole set`],["model","3D"]].map(([id,title])=>
        `<button class="soft" aria-pressed="${id===mode}" data-mode="${id}" ${(id==="model"?!item.models?.length:id!=="single"&&index===comparison)?"disabled":""}>${title}</button>`).join("")}
      ${canReview?('<button id="nominate">'+tr`@reviewer check this version`+"</button>"):""}
      ${sayThis(t.space,tr`Picture “${t.id?t.id+" · ":""}${t.title}” ${[item.version,item.views?.[slot]].filter(Boolean).join(" · ")}: `)}</div>
      <div id="stage" class="${mode}"></div>${mode==="wipe"?('<input type="range" id="divider" aria-label="'+tr`Slider position`+'" value="50">'):""}
      <small>${t.archive?(tr`Separate older reference`+" · "+tr`only checked against the list, not for signing. `):""}${esc(item.batch)} · ${esc(item.version)}&emsp;${esc(item.pin)}</small>`;
    const $=s=>dialog.querySelector(s),stage=$("#stage");
    $("#dismiss").onclick=()=>dialog.close();
    $("#version").onchange=e=>{index=Number(e.target.value);comparison=index?index-1:1;slot=0;render("single");};
    if($("#against"))$("#against").onchange=e=>{comparison=Number(e.target.value);render("single");};
    $("#slot").onchange=e=>{slot=Number(e.target.value);render(mode);};
    dialog.querySelectorAll("[data-mode]").forEach(b=>b.onclick=()=>render(b.dataset.mode));
    if(canReview)$("#nominate").onclick=()=>{dialog.close();review();};
    const asset=(row,image,action)=>post(t.space,{...(t.archive?{archive:true}:{id:t.id}),pin:row.pin,action,image},"task",live.signal);
    if(mode==="model"){
      stage.innerHTML=("<p>"+tr`Loading the shape of the model…`+'</p><canvas width="960" height="960"></canvas>');
      asset(item,item.models[0],"model").then(bytes=>{
        if(live.signal.aborted)return;
        modelView(stage.querySelector("canvas"),bytes,live);
        stage.querySelector("p").textContent=tr`Drag to rotate. Scroll to zoom. Shape preview only, without materials or scene transforms.`;
      }).catch(()=>{if(!live.signal.aborted)stage.textContent=tr`Browser or model lacks preview support. Nothing shown. Open the original file.`;});
      return;
    }
    // Start the first two comparison rows together. Verify later originals as they come into view.
    const waiting=new Map();
    let observer;
    if(mode==="group"){
      observer=new IntersectionObserver(entries=>{
        for(const {target,isIntersecting} of entries)if(isIntersecting&&!live.signal.aborted){
          observer.unobserve(target);
          waiting.get(target)?.();
          waiting.delete(target);
        }
      });
      live.clean.push(()=>observer.disconnect());
    }
    function photo(row,i){
      const box=document.createElement("div");stage.append(box);
      if(row.images[i]===undefined){box.textContent=tr`No matching view in this version. Choose another view`;return;}
      box.textContent=tr`Checking the original…`;
      const load=()=>asset(row,row.images[i],"preview").then(blob=>{
        if(live.signal.aborted)return;
        const img=new Image();
        img.alt=(row.views?.[i]||tr`Picture`)+" · "+row.version;
        img.src=live.url(blob);img.onclick=()=>stage.classList.toggle("full");
        box.replaceChildren(img);
      }).catch(()=>{if(!live.signal.aborted)box.textContent=tr`Image unverified or too large. Nothing shown. Open the original file.`;});
      if(observer&&i>=2){waiting.set(box,load);observer.observe(box);}
      else load();
    }
    if(mode==="group"){
      for(let i=0;i<Math.max(older.images.length,item.images.length);i++){photo(older,i);photo(item,i);}
    }else{
      if(mode!=="single")photo(older,slot);
      photo(item,slot);
    }
    if(mode==="wipe")$("#divider").oninput=e=>stage.style.setProperty("--divider",e.target.value+"%");
  }
  render("single");
  dialog.showModal();
}
