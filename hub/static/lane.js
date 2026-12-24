// All chats of the page hear the server through one connection. A browser opens only six to an address without HTTP/2, and every
// chat needs one that stays open. controller/lanes.py is the other end and says how a break is handled: every stream in the lane
// ends, and each chat asks for its state again.
const SILENT=25000,LOOK=5000,WITHOUT=60000,FIRST=8000;
const text=new TextEncoder(),headers={"X-Hub":"1","Content-Type":"application/json"};
let current=null,older=0;

function connect(){
  const ending=new AbortController(),open=new Map(),dropped=new Map();
  const name=Array.from(crypto.getRandomValues(new Uint8Array(16)),b=>b.toString(16).padStart(2,"0")).join("");
  const lane={name,open,users:0,count:0,missing:false};
  let heard=Date.now(),late=0;
  const call=body=>fetch("/controller/lane",{method:"POST",mode:"same-origin",referrerPolicy:"same-origin",redirect:"error",cache:"no-store",headers,body:JSON.stringify(body)});
  // The connection can die without a word, on a phone that slept. The server gives a sign every five seconds.
  const clock=setInterval(()=>{if(Date.now()-heard>SILENT)lane.lost();},LOOK);
  lane.lost=()=>{
    if(current===lane)current=null;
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
    if(first.done)throw new TypeError("no lane");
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

// Like fetch(route,options) for an answer that stays open.
export async function stream(route,options){
  const {signal}=options,ended=()=>new DOMException("aborted","AbortError");
  if(Date.now()-older<WITHOUT)return fetch(route,options);
  if(signal?.aborted)throw ended();
  const lane=current||=connect();
  lane.users++;
  try{await lane.ready;}
  catch(err){
    lane.leave();
    if(signal?.aborted)throw ended();
    if(!lane.missing)throw err;
    older=Date.now();
    return fetch(route,options);
  }
  if(signal?.aborted){lane.leave();throw ended();}
  const number=++lane.count;
  return new Promise((answer,fail)=>{
    let out;
    const body=new ReadableStream({start(controller){out=controller;}});
    const finish=error=>{
      if(!lane.open.delete(number))return false;
      signal?.removeEventListener("abort",abort);
      if(error){try{out.error(error);}catch{/* Already closed. */}fail(error);}
      else out.close();
      return true;
    };
    const abort=()=>{if(finish(ended())){if(lane.users>1)lane.drop(number);lane.leave();}};
    lane.open.set(number,said=>{
      if(said.lost)finish(new TypeError("connection lost"));
      if(said.status)answer(new Response(body,{status:said.status,headers:{"Content-Type":"application/x-ndjson"}}));
      if(said.data)out.enqueue(text.encode(said.data));
      if(said.end){finish();lane.leave();}
    });
    signal?.addEventListener("abort",abort);
    fetch(route,{...options,signal:undefined,headers:{...options.headers,"X-Lane":lane.name+"/"+number}}).then(async reply=>{
      if(reply.status===202)return;
      if(reply.status===410)return lane.lost();
      // Refused before it reached the lane.
      if(finish(new TypeError("refused")))lane.leave();
    },error=>{if(finish(error))lane.leave();});
  });
}
