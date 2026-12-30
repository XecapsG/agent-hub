// node tests/browser_wait.cjs. The page can take longer to answer than a click takes.
const test=require('node:test'),assert=require('node:assert/strict');
const {until,layout,send,poll,rested}=require('../tools/ultra_wait.cjs');
test('a ready page takes one read',async()=>{
 let reads=0;
 assert.equal(await until('ready',()=>++reads),1);
});
test('a late answer and a late frame',async()=>{
 let reads=0,frames=0;
 const page={evaluate:async()=>++reads===3&&'ready',waitForFunction:async fn=>{
  global.document={fonts:{status:'loaded'},querySelector:()=>({getAnimations:()=>[]})};
  global.requestAnimationFrame=done=>{frames++;setImmediate(done);};
  assert(await fn('header'));
 }};
 assert.equal(await until('answer',()=>page.evaluate()),'ready');
 await layout(page,'header');
 assert(frames>=2);
});
test('a late send is clicked only once',async()=>{
 let reads=0,clicks=0,posted=false;
 const button={isEnabled:async()=>++reads>=2,click:async()=>{
  assert(reads>=2);clicks++;setTimeout(()=>{posted=true;},180);
 }};
 await send(button,()=>posted);
 assert.equal(clicks,1);
});
test('a missing state and a stuck read name their step',async()=>{
 for(const read of [()=>false,()=>new Promise(()=>{})])
  await assert.rejects(until('new report',read,50),/new report/);
});
test('a page error is never retried',async()=>{
 let tries=0;
 await assert.rejects(until('draft',()=>{tries++;throw Error('closed');}),/closed/);
 assert.equal(tries,1);
});
test('a poll waits for the right reply and its body, with one trigger',async()=>{
 let triggers=0,finished=false;
 const p={
  evaluate:async()=>{triggers++;},
  waitForResponse:async match=>{
   const reply=path=>({url:()=> 'https://hub.example.com'+path});
   assert(!match(reply('/api/overview/studio')));
   assert(match(reply('/api/overview')));
   return {finished:()=>new Promise(done=>setTimeout(()=>{finished=true;done();},70))};
  },
  waitForFunction:async()=>assert(finished)
 };
 await poll(p,'/api/overview');
 assert.equal(triggers,1);
 p.waitForResponse=async()=>({finished:async()=>Error('lost reply')});
 await assert.rejects(poll(p,'/api/overview'),/lost reply/);
});
test('a moving helper and a late scroll both reset the wait',async()=>{
 let reads=0;
 const box=await rested({evaluate:async()=>++reads<2?null:{x:reads<4?1:2,scroll:reads<7?0:80}},'#helper');
 assert.deepEqual(box,{x:2,scroll:80});
});
test('layout waits for a finite transition and names a broken page',async()=>{
 const page={waitForFunction:async(fn,selector)=>{
  let moving=true;
  global.requestAnimationFrame=done=>setImmediate(done);
  global.document={fonts:{status:'loaded'},querySelector:()=>({getAnimations:()=>[
   {playState:'running',effect:{getComputedTiming:()=>({endTime:moving?200:Infinity})}}
  ]})};
  assert.equal(await fn(selector),false);
  moving=false;assert(await fn(selector));
 }};
 await layout(page,'#bar');
 page.waitForFunction=async()=>{throw Error('timeout');};
 await assert.rejects(layout(page,'#bar'),/#bar.*timeout/);
});
