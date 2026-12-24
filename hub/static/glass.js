// The glass over the picture: how much of it may be left under words, and what happens on a computer that cannot keep up with the blur.
const root=document.documentElement,KEY=root.dataset.hub+"-plain-glass",DAY=86400000;
let slow=0,seen=0,busy=false;

const linear=v=>v<=10.31?v/3294.6:((v/255+.055)/1.055)**2.4;
const shine=(r,g,b)=>.2126*linear(r)+.7152*linear(g)+.0722*linear(b);
const CELL=16,BRIGHT=.3;
// How strong an own picture may be, so that light letters and the bare icons still show on a white one. The middle of the whole window
// and of its upper and lower edge decide. The pictures that come with the Hub were made for this page.
function strength(data,w,h){
  const middle=(from,to)=>{
    const cells=[];
    for(let i=Math.floor(from*h)*w*4;i<Math.ceil(to*h)*w*4;i+=4)cells.push(shine(data[i],data[i+1],data[i+2]));
    return cells.sort((a,b)=>a-b)[cells.length>>1];
  };
  const most=Math.max(middle(0,1),middle(0,.08),middle(.88,1)),grey=v=>1.055*v**(1/2.4)-.055;
  return most>BRIGHT?grey(BRIGHT)/grey(most):1;
}
// The window in cells of 16 pixels with the picture in its place, for the question below. `soften`: an own picture, see above.
export function through(image,wide,high,left,top,soften=false){
  const canvas=document.createElement("canvas"),w=canvas.width=Math.ceil(innerWidth/CELL),h=canvas.height=Math.ceil(innerHeight/CELL);
  const pen=canvas.getContext("2d",{willReadFrequently:true});
  pen.imageSmoothingQuality="high";
  pen.drawImage(image,left/CELL,top/CELL,wide/CELL,high/CELL);
  const data=pen.getImageData(0,0,w,h).data,strong=soften?strength(data,w,h):1;
  if(strong<1)for(let i=0;i<data.length;i++)data[i]*=strong;
  // How much of the picture may be left between these edges (pixels), so that a ground of this tint stays darker than the limit?
  // Its brightest cell decides, because words scroll over all of them.
  const share=({from=0,to=innerWidth,above=innerHeight,below=0,limit,tint})=>{
    const cells=[];
    for(let y=Math.floor(below/CELL);y<Math.min(h,above/CELL);y++)for(let x=Math.floor(from/CELL);x<Math.min(w,to/CELL);x++){
      const i=(y*w+x)*4;
      cells.push([shine(data[i],data[i+1],data[i+2]),i]);
    }
    if(!cells.length)return 1;
    const i=cells.reduce((a,b)=>b[0]>a[0]?b:a)[1];
    let part=1;
    while(part>.12&&shine(...tint.map((v,n)=>v+(data[i+n]-v)*part))>limit)part-=.01;
    return part;
  };
  return {share,strong};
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
