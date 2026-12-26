// A row the owner can push aside. The row leaves this list only: what it shows stays where it belongs.
const START=8;
export function pushable(list,{row,done,busy}){
  let drag=null;
  const settle=node=>{node.classList.add("settling");node.style.transform=node.style.opacity="";};
  list.addEventListener("pointerdown",e=>{
    const node=e.target.closest(row);
    if(node&&e.isPrimary&&e.button===0&&!e.target.closest("[data-away]"))drag={node,x:e.clientX,y:e.clientY,id:e.pointerId,by:0,on:false};
  });
  list.addEventListener("pointermove",e=>{
    if(!drag||e.pointerId!==drag.id)return;
    const x=e.clientX-drag.x,y=e.clientY-drag.y;
    if(!drag.on){
      if(Math.abs(y)>START&&Math.abs(y)>=Math.abs(x)){drag=null;return;}
      if(Math.abs(x)<=START||!drag.node.isConnected)return;
      try{drag.node.setPointerCapture(drag.id);}catch{drag=null;return;}
      drag.on=true;busy(true);drag.node.classList.remove("settling");
    }
    drag.by=x;
    drag.node.style.transform=`translateX(${x}px)`;
    drag.node.style.opacity=String(Math.max(.25,1-Math.abs(x)/drag.node.clientWidth));
  });
  const end=e=>{
    if(!drag||e.pointerId!==drag.id)return;
    // Taking capture from a child also sends a loss event through this list.
    if(e.type==="lostpointercapture"&&e.target!==drag.node)return;
    const {node,by,on}=drag;
    drag=null;
    if(!on)return;
    // The click that ends a drag must not open the row.
    const swallow=c=>{c.stopPropagation();c.preventDefault();};
    addEventListener("click",swallow,{capture:true,once:true});
    setTimeout(()=>removeEventListener("click",swallow,{capture:true}),60);
    busy(false);
    if(e.type==="pointerup"&&Math.abs(by)>Math.min(110,node.clientWidth*.35))done(node.dataset.key,node.dataset.set);
    else settle(node);
  };
  for(const name of ["pointerup","pointercancel","lostpointercapture"])list.addEventListener(name,end);
  list.addEventListener("dragstart",e=>{if(e.target.closest(row))e.preventDefault();});
  list.addEventListener("click",e=>{
    const button=e.target.closest("[data-away]");
    if(button){const {key,set}=button.closest(row).dataset;done(key,set);}
  });
}
