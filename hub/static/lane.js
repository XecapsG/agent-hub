// All chats of the page hear the server through one connection. A browser opens only six to an address without HTTP/2, and every
// chat needs one that stays open. controller/lanes.py is the other end and says how a break is handled: every stream in the lane
// ends, and each chat asks for its state again.
const SILENT=25000,LOOK=5000,WITHOUT=60000,FIRST=8000,BRIEF=2000,FEW=3;
const text=new TextEncoder(),headers={"X-Hub":"1","Content-Type":"application/json"};
let current=null,older=-Infinity,busy=0,failing=null;
const waiting=[],ended=()=>new DOMException("aborted","AbortError");

function connect(){
  const ending=new AbortController(),open=new Map(),dropped=new Map();
  const name=Array.from(crypto.getRandomValues(new Uint8Array(16)),b=>b.toString(16).padStart(2,"0")).join("");
  const lane={name,open,users:0,count:0,missing:false};
  let heard=Date.now(),late=0;
  const call=body=>fetch("/controller/lane",{method:"POST",mode:"same-origin",referrerPolicy:"same-origin",redirect:"error",cache:"no-store",headers,body:JSON.stringify(body)});
  // The connection can die without a word, on a phone that slept. The server gives a sign every five seconds.
  const clock=setInterval(()=>{
    const now=Date.now();
    if(now<heard||now-heard>SILENT)lane.lost();
    for(const [id,at] of dropped)if(now-at>10000)dropped.delete(id);
  },LOOK);
  lane.lost=()=>{
    if(current===lane){
      if(lane.missing)older=performance.now();
      current=null;
    }
    clearInterval(clock);
    clearTimeout(late);
    clearTimeout(mute);
    ending.abort();
    for(const tell of [...open.values()])tell({lost:true});
  };
  // Many chats leave together when the page is hidden. The last one closes the lane, so nobody has to be told apart.
  const gone=new Set();
  lane.drop=number=>{
    dropped.set(number,Date.now());
    gone.add(number);
    late||=setTimeout(()=>{late=0;for(const n of gone)call({lane:name,drop:n}).catch(()=>{});gone.clear();},50);
  };
  lane.leave=()=>{if(!--lane.users)lane.lost();};
  // Refused, or without a first line: each chat then asks on a connection of its own, as before there were lanes.
  const mute=setTimeout(()=>{lane.missing=true;lane.lost();},FIRST);
  lane.ready=(async()=>{
    const answer=await fetch("/controller/lane",{method:"POST",mode:"same-origin",referrerPolicy:"same-origin",redirect:"error",cache:"no-store",headers,signal:ending.signal,body:JSON.stringify({lane:name})});
    lane.missing=!answer.ok;
    if(!answer.ok)throw new TypeError("no lane");
    const reader=answer.body.pipeThrough(new TextDecoderStream()).getReader();
    const first=await reader.read();
    if(first.done){lane.missing=true;throw new TypeError("no lane");}
    clearTimeout(mute);
    listen(reader,first.value);
  })();
  lane.ready.catch(lane.lost);
  async function listen(reader,rest){
    try{
      for(;;){
        heard=Date.now();
        const lines=rest.split("\n");
        rest=lines.pop();
        for(const line of lines){
          const said=line?JSON.parse(line):{};
          if(open.has(said.id))open.get(said.id)(said);
          else if(said.id&&Date.now()-(dropped.get(said.id)||0)>10000)lane.drop(said.id);
        }
        const {done,value}=await reader.read();
        if(done)break;
        rest+=value;
      }
    }catch{/* The connection broke. */}
    lane.lost();
  }
  return lane;
}

// Without a lane: a connection of its own. The browser may have only six for everything, so it stays open for a chat on the screen
// (`near`) alone. The others come one after the other, a few at a time, each for a moment. After a minute all try the lane again.
async function alone(route,{near,signal,...options}){
  if(signal?.aborted)throw ended();
  const far=near&&!near(),ending=new AbortController(),abort=()=>ending.abort();
  if(far&&busy>=FEW)await new Promise((go,fail)=>{
    const turn=()=>{signal?.removeEventListener("abort",leave);go();};
    const leave=()=>{waiting.splice(waiting.indexOf(turn),1);fail(ended());};
    waiting.push(turn);
    signal?.addEventListener("abort",leave,{once:true});
  });
  else if(far)busy++;
  let place=far,first=far,out,timer,clock;
  const over=()=>{
    clearTimeout(timer);
    clearInterval(clock);
    signal?.removeEventListener("abort",abort);
    if(!place)return;
    place=false;
    if(waiting.length)waiting.shift()();
    else busy--;
  };
  // For the chat this is an answer that has come to its end. It asks again.
  const stop=()=>{over();try{out.close();}catch{/* Not begun, or already closed. */}abort();};
  const until=ms=>{clearTimeout(timer);timer=setTimeout(stop,ms);};
  if(signal?.aborted){over();throw ended();}  // It left in the moment in which its turn came.
  signal?.addEventListener("abort",abort);
  until(far?FIRST:SILENT);
  let answer;
  try{answer=await fetch(route,{...options,signal:ending.signal});}
  catch(err){over();throw err;}
  if(!answer.ok||!answer.body){over();return answer;}
  const reader=answer.body.getReader();
  return new Response(new ReadableStream({
    start(control){
      out=control;
      if(far)return;
      until(Math.max(BRIEF,older+WITHOUT-performance.now()));
      if(near)clock=setInterval(()=>{if(!near())stop();},BRIEF);  // Another chat came on the screen.
    },
    async pull(){
      try{
        const {done,value}=await reader.read();
        if(done){over();return out.close();}
        out.enqueue(value);
        if(first){first=false;until(BRIEF);}
      }catch(err){over();out.error(err);}
    },
    cancel(){over();abort();},
  }),{status:answer.status,headers:answer.headers});
}

// Open the shared connection while status is on its way. A watch still needs its own ticket.
// Each check releases its place even if it was refused or the page went to sleep.
export function prepare(){
  if(performance.now()-older<WITHOUT)return;
  const lane=current||=connect();
  lane.users++;
  return lane.leave;
}

// Replacing a watch can use this connection while another chat keeps it open.
export const shared=()=>current?.open.size>1;

// Like fetch(route,options) for an answer that stays open. `near` in the options tells whether its chat is on the screen.
export async function stream(route,options){
  const {signal}=options;
  if(signal?.aborted)throw ended();
  if(performance.now()-older<WITHOUT)return alone(route,options);
  const lane=current||=connect();
  lane.users++;
  try{await lane.ready;failing=null;}
  catch(err){
    lane.leave();
    if(signal?.aborted)throw ended();
    // The Hub refuses for a moment while it restarts. A line that breaks every time never lets a lane through.
    if(!lane.missing){
      failing??=performance.now();
      if(performance.now()-failing<FIRST)throw err;
      lane.missing=true;  // Every chat waiting on this lane takes the same path.
      if(!current)older=performance.now();
    }
    failing=null;
    return alone(route,options);
  }
  if(signal?.aborted){lane.leave();throw ended();}
  const number=++lane.count;
  return new Promise((answer,fail)=>{
    // Other chats can keep the lane alive while this watch never starts or falls silent.
    const joining=new AbortController();
    let out,timer;
    const body=new ReadableStream({start(controller){out=controller;}});
    const finish=error=>{
      if(!lane.open.delete(number))return false;
      clearTimeout(timer);
      joining.abort();
      signal?.removeEventListener("abort",abort);
      if(error){try{out.error(error);}catch{/* Already closed. */}fail(error);}
      else out.close();
      return true;
    };
    const abort=()=>{if(finish(ended())){if(lane.users>1)lane.drop(number);lane.leave();}};
    timer=setTimeout(abort,SILENT);
    lane.open.set(number,said=>{
      clearTimeout(timer);
      timer=setTimeout(abort,SILENT);
      if(said.lost)finish(new TypeError("connection lost"));
      if(said.status)answer(new Response(body,{status:said.status,headers:{"Content-Type":"application/x-ndjson"}}));
      if(said.data)out.enqueue(text.encode(said.data));
      if(said.end){finish();lane.leave();}
    });
    signal?.addEventListener("abort",abort);
    fetch(route,{...options,near:undefined,signal:joining.signal,headers:{...options.headers,"X-Lane":lane.name+"/"+number}}).then(async reply=>{
      if(reply.status===202)return;
      if(reply.status===410)return lane.lost();
      // Refused before it reached the lane.
      if(finish(new TypeError("refused")))lane.leave();
    },error=>{if(finish(error))lane.leave();});
  });
}
