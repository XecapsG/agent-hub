// The glass over the picture: how much of it may be left under words, and what happens on a computer that cannot keep up with the blur.
const root=document.documentElement,KEY=root.dataset.hub+"-plain-glass",DAY=86400000;
let slow=0,seen=0,busy=false;

const linear=v=>v<=10.31?v/3294.6:((v/255+.055)/1.055)**2.4;
const shine=(r,g,b)=>.2126*linear(r)+.7152*linear(g)+.0722*linear(b);
const CELL=16;
// The window in cells of 16 pixels with the picture in its place, for the question below.
export function through(image,wide,high,left,top){
  const canvas=document.createElement("canvas"),w=canvas.width=Math.ceil(innerWidth/CELL),h=canvas.height=Math.ceil(innerHeight/CELL);
  const pen=canvas.getContext("2d",{willReadFrequently:true});
  pen.imageSmoothingQuality="high";
  pen.drawImage(image,left/CELL,top/CELL,wide/CELL,high/CELL);
  const data=pen.getImageData(0,0,w,h).data;
  // How much of the picture may be left between these edges (pixels), so that a ground of this tint stays darker than the limit?
  // Its brightest cell decides, because words scroll over all of them.
  return ({from=0,to=innerWidth,above=innerHeight,below=0,limit,tint})=>{
    const cells=[];
    for(let y=Math.floor(below/CELL);y<Math.min(h,above/CELL);y++)for(let x=Math.floor(from/CELL);x<Math.min(w,to/CELL);x++){
      const i=(y*w+x)*4;
      cells.push([shine(data[i],data[i+1],data[i+2]),i]);
    }
    if(!cells.length)return 1;
    const i=cells.reduce((a,b)=>b[0]>a[0]?b:a)[1];
    let share=1;
    while(share>.12&&shine(...tint.map((v,n)=>v+(data[i+n]-v)*share))>limit)share-=.01;
    return share;
  };
}

// Half of the frames of one second take longer than this: the page is slow, not one task.
const LATE=30;
function pace(){
  return new Promise(done=>{
    const gaps=[];
    let last=0;
    requestAnimationFrame(function tick(now){
      if(last)gaps.push(now-last);
      last=now;
      if(gaps.length<41)requestAnimationFrame(tick);
      else done(gaps.sort((a,b)=>a-b)[20]);
    });
  });
}
// Three slow looks in a row, and the glass becomes plain for a day. Colours and edges stay.
async function watch(){
  if(busy||document.hidden||root.dataset.glass)return;
  busy=true;seen++;
  slow=await pace()>LATE?slow+1:0;
  busy=false;
  if(slow<3)return;
  root.dataset.glass="plain";
  try{localStorage.setItem(KEY,Date.now());}catch{/* Private window: it is measured again next time. */}
}
try{if(Date.now()-Number(localStorage.getItem(KEY))<DAY)root.dataset.glass="plain";}catch{/* As above. */}
// A still page is measured after loading. A moving picture is what costs, so then it goes on.
setInterval(()=>{if(seen<4||document.querySelector("#wall.art-moving"))watch();},4000);
