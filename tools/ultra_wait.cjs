// Repeat only a read. The clock is outside the page, even when its timers are stopped.
const {setTimeout:pause}=require('node:timers/promises');
async function until(step,read,ms=3000){
 let timer,expired=false;
 const limit=new Promise((_,fail)=>{timer=setTimeout(()=>{expired=true;fail(Error(step+' after '+ms+' ms'));},ms);});
 try{
  while(!expired){
   const result=await Promise.race([limit,Promise.resolve(read())]);
   if(result)return result;
   await Promise.race([limit,pause(40)]);
  }
 }finally{clearTimeout(timer);}
}
// ResizeObserver can schedule another frame to fit the bar.
async function layout(p,selector){
 try{
  await p.waitForFunction(async selector=>{
   const frame=()=>new Promise(done=>requestAnimationFrame(done));
   await frame();await frame();
   const root=document.querySelector(selector);
   return root&&document.fonts.status==='loaded'&&!root.getAnimations({subtree:true}).some(a=>
    a.playState==='running'&&a.effect?.getComputedTiming().endTime!==Infinity);
  },selector,{timeout:3000});
 }catch(e){throw Error('Layout of '+selector+': '+e.message);}
}
// After a message the button comes back with the next reading, which takes longer on a busy computer.
async function send(button,posted){
 await until('Send stays off',()=>button.isEnabled(),15000);
 await button.click({timeout:3000});
 await until('No send request',posted);
}
// A visibility change asks for a fresh reading. A project list follows the summary.
async function poll(p,path){
 await until('No reply from '+path,async()=>{
  const [reply]=await Promise.all([
   p.waitForResponse(r=>{const name=new URL(r.url()).pathname;return name===path||/^\/api\/overview\/./.test(path)&&name.startsWith(path+'/');},{timeout:3000}),
   p.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')))
  ]);
  const error=await reply.finished();
  if(error)throw error;
  return true;
 });
 await layout(p,'body>header');
}
// A swipe can keep scrolling after the finger leaves the screen.
async function rested(p,selector,hit=false){
 let last,since;
 return until('Movement of '+selector,async()=>{
  const box=await p.evaluate(([selector,hit])=>{
   const e=document.querySelector(selector),r=e?.getBoundingClientRect();
   if(!r?.width||e.closest('.moving,.carried'))return;
   if(hit&&!e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)))return;
   return {x:r.x,y:r.y,width:r.width,height:r.height,scroll:document.querySelector('#view .workspace')?.scrollTop};
  },[selector,hit]);
  const key=JSON.stringify(box);
  if(!box||key!==last){last=key;since=performance.now();return false;}
  return performance.now()-since>=330&&box;
 },6000);
}
module.exports={until,layout,send,poll,rested};
