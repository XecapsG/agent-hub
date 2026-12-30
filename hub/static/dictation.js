// A microphone click records in this page only. Short pieces go to the recognizer on the
// owner's own server and come back as a draft. Only an explicit send action delivers it.
import {phrases,say,tr} from "./lang.js";
import {better,reread} from "./hearing.js";
import * as prompts from "./prompts.js";
import {chineseView} from "./shown.js";
const MIC=document.documentElement.dataset.hub+"-mic",BLOCK=2048, PAUSE=.8, SHORTEST=.6, LONGEST=20, FRESH=.7, QUIET=.0015;
// Give the microphone back after this many silent seconds, sooner once the owner is in another window.
const IDLE=45, AWAY=20;
// The Hub or the recognizer may restart meanwhile. Keep recording and wait this many seconds for it.
const PATIENCE=60;
// One request that gets no answer for this long is given up and sent again.
const STALLED=30000;
// Afterwards read the recording again in long stretches. Up to this many seconds.
const STRETCH=28, AGAIN=300;
let remembered=null;
// Inputs that carry the computer's own sound, not a voice.
const LOOPBACK=/stereo mix|\u7acb\u4f53\u58f0\u6df7\u97f3|what u hear|virtual|cable|loopback|blackhole/i;
const phone=/iPhone|iPad|Android/.test(navigator.userAgent) || navigator.platform==="MacIntel" && navigator.maxTouchPoints>1;
const between=(a,b)=>a+(/[A-Za-z0-9.,!?;:%)]$/.test(a)&&/^[A-Za-z0-9(]/.test(b)?" ":"")+b;

// A recognizer can loop on a word. Keep the draft for review.
const looping=words=>/(?:^|[\s,\uff0c\u3002.!?])([a-z0-9]+)(?:[\s,\uff0c\u3002.!?]+\1\b){15}/i.test(words) ||
  /([\u3400-\u9fff]{1,8})(?:[\s,\uff0c\u3002.!?]*\1){15}/.test(words);

function volume(data){
  let power=0;
  for(const v of data)power+=v*v;
  return Math.sqrt(power/data.length);
}

async function pcm(blocks,rate){
  const size=blocks.length*BLOCK;
  const offline=new OfflineAudioContext(1,Math.ceil(size*16000/rate),16000);
  const buffer=offline.createBuffer(1,size,rate),source=offline.createBufferSource();
  blocks.forEach((b,i)=>buffer.copyToChannel(b.data,0,i*BLOCK));
  source.buffer=buffer;
  source.connect(offline.destination);
  source.start();
  const samples=(await offline.startRendering()).getChannelData(0);
  const bytes=new Uint8Array(samples.length*2),view=new DataView(bytes.buffer);
  samples.forEach((v,i)=>view.setInt16(i*2,Math.max(-1,Math.min(1,v))*32767,true));
  let text="";
  for(let i=0;i<bytes.length;i+=32768)text+=String.fromCharCode.apply(null,bytes.subarray(i,i+32768));
  return btoa(text);
}
// Nothing is played back here. Echo cancellation would put Windows into its call mode for every program.
const voice={echoCancellation:false,noiseSuppression:true,autoGainControl:true};
const desktop=/\bWindows\b.*\bElectron\//.test(navigator.userAgent);
const tablet=/Android\/\d+\.\d+\.\d+$/.test(navigator.userAgent);
const blocked={NotAllowedError:tablet?tr`App lacks microphone access. Nothing recorded. Allow microphone access in the phone’s app settings.`:
  desktop?tr`In Windows Settings, allow desktop apps to use the microphone, then try again.`:
  tr`Browser lacks microphone access. Nothing recorded. Allow the microphone in the address bar.`,
  NotFoundError:tr`No microphone found. Nothing recorded. Connect a microphone.`,NotReadableError:tr`Microphone unavailable. Nothing recorded. Check whether another app is using it.`};

export function dictation({text,mic,hint,controls,post,ticket,renew,about,turned=()=>{},wanted=()=>false}){
  let active=null;
  const current=()=>!!active;
  const listening=()=>active?.began!=null;
  const label=value=>{mic.querySelector("span").textContent=value;};
  const name=stream=>stream.getAudioTracks()[0]?.label||tr`System default`;
  const seconds=(s,count)=>count*BLOCK/s.context.sampleRate;

  const closeStream=stream=>stream.getTracks().forEach(track=>track.stop());
  function release(s){
    clearTimeout(s.watchdog);
    s.opened.forEach(closeStream);
    s.spares=[];
    if(s.context.state!=="closed")s.context.close().catch(()=>{});
  }
  async function open(s,audio){
    const stream=await navigator.mediaDevices.getUserMedia({audio});
    s.opened.push(stream);
    if(active!==s || s.stopping)closeStream(stream);
    return stream;
  }
  // The report ranks lost audio and loops above a short final. The hint puts the short final first.
  function result(s,warning,failure){
    const {review,words,full}=s;
    const reason=full?5:review.has("missed")?3:review.has("loop")?4:review.has("partial")?2:review.size?1:0;
    const check=!full && review.size && (words || reason!==1);
    if(failure==="cancel" || !warning && !full && !check && (!s.frames || words && !s.spoken().trim()))
      return {outcome:"stopped",reason:6};
    if(warning || check)return {outcome:failure||"stopped",reason};
    if(words && !full)return {outcome:"text",reason};
    return {outcome:failure||(s.heard?"no-words":"silent"),reason};
  }
  function message(s,warning,{reason,outcome}){
    if(warning)return warning;
    if(reason===6)return tr`Recording ended.`;
    if(reason===5)return tr`The box is full, and the rest was not written. Please speak in shorter parts.`;
    if(s.review.has("partial"))return tr`Only part of the draft was confirmed. Review it before sending.`;
    if(reason===3)return tr`Microphone input was interrupted. Some words may be missing. Review the draft before sending.`;
    if(reason===4)return tr`Speech recognition repeated a word. Draft may be wrong. Check the draft.`;
    if(reason===1 && s.words)return tr`Speech missed in one segment. Draft may be incomplete. Check the draft.`;
    if(s.translation==="failed")return prompts.chinese(s.spoken())?tr`Translation failed. Chinese kept. Check the original. Translation will retry on send.`:tr`English cleanup failed. Original kept. Check the draft.`;
    if(outcome==="text"){
      if(s.translation)return s.translation==="translated"?tr`Now in English. Check it, then send.`:tr`Your English is polished. Check it, then send.`;
      if(prompts.off(s.spoken(),about))return tr`ZH→EN is off, so your own words go out. Click “My words” to turn ZH→EN on.`;
      return tr`${s.idle?tr`You were quiet for a while, so recording stopped. Click the microphone to go on. `:""}Turned into text. The microphone is off.`;
    }
    if(s.heard)return tr`Sound detected but no words recognized. No text added. Speak again closer to the microphone.`;
    return tr`Microphone silent. No text added. ${phone?tr`Please check the microphone permission of your phone.`:
      tr`Check whether the headset microphone is muted.`}`;
  }
  // Numbers and the device name only, so a silent microphone can be told from a lost recording.
  function report(s,{outcome,reason},muted){
    post("voice",{ticket:ticket(),report:{outcome,reason,seconds:Math.round(s.began==null?0:(performance.now()-s.began)/1000),
      peak:Number(s.top.toFixed(4)),frames:s.frames,pieces:s.pieces,inputs:s.inputs,muted,switched:!!s.switched,
      known:!!s.known,english:s.translation==="failed"?"failed":s.translation?"done":prompts.state(),held:s.opened.filter(stream=>stream.getTracks().some(t=>t.readyState==="live")).length,
      device:s.device.slice(0,80)}}).catch(()=>{});
  }
  function finish(s,warning="",failure){
    if(active!==s)return;
    const muted=!!s.stream?.getAudioTracks()[0]?.muted;
    clearTimeout(s.timer);
    clearTimeout(s.limit);
    for(const piece of s.queue)if(piece.line)s.insert(piece.line);
    s.blocks.length=s.queue.length=s.heardAll.length=0;
    s.cancel.abort();
    release(s);
    active=null;
    mic.setAttribute("aria-pressed","false");
    mic.style.removeProperty("--level");
    label(tr`Voice input`);
    controls();
    const final=result(s,warning,failure),complete=final.outcome==="text";
    hint(message(s,warning,final),complete);
    report(s,final,muted);
    s.resolve(complete);
    // Recognition may finish after the owner has started typing in the other chat.
    if(text.isConnected && !document.hidden && (document.activeElement===mic || document.activeElement===document.body))text.focus();
  }
  // Recognize whole sentences: a long mixed recording can lose one of its languages.
  function cut(s,count=s.blocks.length){
    const blocks=s.blocks.splice(0,count);
    // Once a second pass is too long, only pending pieces still need their audio.
    s.total+=blocks.length;
    const piece={blocks};
    if(seconds(s,s.total)<=AGAIN)s.heardAll.push(piece);
    else s.heardAll.length=0;
    s.queue.push(piece);
    s.voiced=s.blocks.filter(b=>b.level>QUIET).length;
    s.silent=s.seen=s.peak=0;
  }
  function hear(s,data){
    if(active!==s || s.stopping==="ended")return;
    const level=volume(data);
    s.peak=Math.max(s.peak,level);
    const heard=s.heard;
    s.top=Math.max(s.top,level);
    s.frames++;
    s.recent=Math.max(level,s.recent*.97);
    const loud=level>Math.max(QUIET,s.peak*.1);
    s.blocks.push({data,level});
    mic.style.setProperty("--level",Math.min(1,level*8).toFixed(2));
    s.quiet=loud?0:s.quiet+1;
    if(!s.stopping && seconds(s,s.quiet)>=(document.hasFocus()?IDLE:AWAY)){s.idle=true;stop();return;}
    s.silent=loud?0:s.silent+1;
    if(loud)s.voiced++;
    if(loud && !heard)hint(mic.id==="mic"?tr`Listening`+" · "+tr`↑ sends right away. Click the microphone to stop`:tr`Listening`);
    if(!s.voiced)s.blocks.splice(0,Math.max(0,s.blocks.length-12));
    else if(seconds(s,s.silent)>=PAUSE && seconds(s,s.voiced)>=SHORTEST)cut(s);
    else if(seconds(s,s.blocks.length)>=LONGEST){
      // No pause for a long time. Split where the last few seconds were quietest.
      const from=Math.floor(s.blocks.length*.75),tail=s.blocks.slice(from).map(b=>b.level);
      cut(s,from+tail.indexOf(Math.min(...tail))+1);
    }
    pump(s);
  }
  // Nothing recognized yet: listen on the other microphones too and move to one that clearly hears the voice.
  async function search(s){
    if(phone || active!==s || s.stopping || s.words)return;
    if(!s.heard)hint(tr`No sound yet. No text added. Keep speaking while other microphones are checked.`);
    const known=new Set([s.stream.getAudioTracks()[0]?.getSettings().groupId]);
    const found=(await navigator.mediaDevices.enumerateDevices()).filter(d=>d.kind==="audioinput");
    s.inputs=found.length;
    for(const item of found){
      if(active!==s || s.stopping || s.switched || s.words)return;
      if(["default","communications"].includes(item.deviceId) || known.has(item.groupId) || LOOPBACK.test(item.label))continue;
      known.add(item.groupId);
      try{
        const stream=await open(s,{...voice,deviceId:{exact:item.deviceId}});
        if(active!==s || s.stopping || s.switched){closeStream(stream);return;}
        const spare={stream,id:item.deviceId,blocks:[],hits:0};
        spare.node=listen(s,stream,data=>{
          if(active!==s || s.stopping || !s.spares.includes(spare))return;
          const level=volume(data);
          spare.blocks.push({data,level});
          spare.blocks.splice(0,Math.max(0,spare.blocks.length-24));
          spare.hits=level>Math.max(.004,s.recent*3)?spare.hits+1:Math.max(0,spare.hits-.2);
          if(s.words)drop(s);
          else if(spare.hits>=4)change(s,spare);
        });
        s.spares.push(spare);
      }catch{/* This input is busy or gone. Try the next one. */}
    }
    if(!s.spares.length && !s.heard && active===s && !s.stopping)hint(tr`No sound from the microphone. No text added. Check whether it is muted.`);
  }
  function drop(s,keep){
    for(const spare of s.spares)if(spare!==keep){
      spare.node.disconnect();
      closeStream(spare.stream);
    }
    s.spares=[];
  }
  function change(s,spare){
    drop(s,spare);
    // The new input replaces the unfinished audio. Ignore late blocks and its old preview.
    if(s.voiced)s.review.add("missed");
    s.node.port.onmessage=null;
    s.node.disconnect();
    closeStream(s.stream);
    Object.assign(s,{stream:spare.stream,node:spare.node,switched:true,blocks:spare.blocks,
      voiced:spare.blocks.length,silent:0,quiet:0,seen:0,peak:0,device:name(spare.stream)});
    s.watchTrack?.(spare.stream);
    spare.node.port.onmessage=e=>hear(s,e.data);
    remembered=spare.id;
    try{localStorage.setItem(MIC,spare.id);}catch{/* Private window: choose again next time. */}
    hint(tr`Switched to “${s.device}”, a microphone with sound. Please go on.`);
  }
  function listen(s,stream,receive){
    const node=new AudioWorkletNode(s.context,"recorder");
    node.port.onmessage=e=>receive(e.data);
    s.context.createMediaStreamSource(stream).connect(node).connect(s.context.destination);
    return node;
  }
  async function recognize(s,blocks){
    s.pieces++;
    const audio=await pcm(blocks,s.context.sampleRate);
    for(;;){
      let problem=tr`Transcription incomplete. Words may be missing. Check the draft.`;
      if(ticket())try{
        const res=await post("voice",{ticket:ticket(),audio},AbortSignal.any?.([s.cancel.signal,AbortSignal.timeout(STALLED)])||s.cancel.signal);
        const data=await res.json().catch(()=>({}));
        if(active!==s)throw new DOMException("stopped","AbortError");
        if(res.ok){
          if(typeof data?.text!=="string")throw new TypeError();
          if(s.lost){s.lost=0;hint(s.stopping?tr`Finishing the last sentence…`:tr`Connected again. Please go on.`);}
          return data.text;
        }
        problem=say(data?.error,tr`Speech recognition unavailable. No text added. Try again later.`);
        if(res.status<409)throw new Error(problem);
        // The ticket belonged to the server before its restart.
        if(res.status===409)await renew();
      }catch(err){
        // A mobile fetch may abort on lock even though the owner has not cancelled.
        if(s.cancel.signal.aborted||!(err instanceof TypeError)&&err.name!=="TimeoutError"&&err.name!=="AbortError")throw err;
      }
      else await renew();
      // A phone may cut off a page in the background. The words wait until the owner is back.
      if(document.hidden)s.lost=0;
      else s.lost||=performance.now();
      if(s.lost && performance.now()-s.lost>PATIENCE*1000)throw new Error(problem);
      hint(s.stopping?tr`Recognition interrupted. Text unconfirmed. Trying again. Please wait.`:tr`Recognition interrupted. Text unconfirmed. Trying again. Keep talking.`);
      await new Promise(resolve=>setTimeout(resolve,700));
      if(active!==s)throw new DOMException("stopped","AbortError");
    }
  }
  async function pump(s){
    if(s.running)return;
    s.running=true;
    try{
      while(active===s){
        const edits=s.edits,stream=s.stream,piece=s.queue[0];
        // The owner may have corrected everything we heard.
        if(piece?.trimmed && !piece.blocks.some(b=>b.level>QUIET)){s.queue.shift();s.settle();continue;}
        if(!piece && (s.stopping || !s.voiced || seconds(s,s.blocks.length-s.seen)<FRESH))break;
        // A queued piece is final. Otherwise preview a snapshot while recording goes on.
        const count=piece?0:s.blocks.length;
        if(!piece)s.seen=count;
        const words=piece?.line || await recognize(s,piece?piece.blocks:s.blocks.slice());
        await s.calm();
        if(active!==s)break;
        if(piece?.line){s.queue.shift();s.insert(piece.line);continue;}
        if(edits!==s.edits || !piece && stream!==s.stream)continue;
        if(piece)s.queue.shift();
        s.show(words,count,piece);
        if(piece && s.words)s.settle();
      }
    }catch(err){
      if(active===s)finish(s,err.name==="AbortError"?tr`Transcription stopped early. Check the draft for missing words.`:err.message,"recognizer");
    }
    if(s.stopping==="ended" && !s.queue.length && active===s){
      if(!s.review.size && !s.full){
        await again(s).catch(()=>{});
        await turn(s).catch(()=>{if(active===s)s.translation="failed";});
      }
      finish(s);
    }
    s.running=false;
  }
  // Whole stretches read better than single phrases. Never replace words the owner has edited.
  async function again(s){
    if(s.heardAll.length<2 || s.touched)return;
    hint(tr`Checking the whole passage once more…`);
    const stretches=[];
    for(const {blocks,words} of s.heardAll){
      if(!stretches.length || seconds(s,stretches.at(-1).audio.length+blocks.length)>STRETCH)
        stretches.push({audio:[],draft:[]});
      const stretch=stretches.at(-1);
      stretch.audio.push(...blocks);
      stretch.draft.push(words);
    }
    let words="";
    for(const {audio,draft} of stretches){
      const part=await recognize(s,audio);
      if(!part.trim() || looping(part))return;
      // A pause can be the only boundary between two instructions.
      const kept=reread(draft.join("\n"),part);
      if(!kept)return;
      words=kept.split("\n").reduce(between,words);
    }
    await s.calm();
    if(active===s && !s.touched)s.replace(words);
  }
  // What was just said in Chinese becomes an English prompt. The page keeps the Chinese, see `turned`.
  async function turn(s){
    if(active!==s || !s.words)return;
    const said=s.spoken();
    if(!wanted(said,true))return;
    if(chineseView)return prompts.tongueOf(text)?.prepare(said);
    clearTimeout(s.limit);
    hint(prompts.chinese(said)?tr`Putting it into English…`:tr`Polishing your English…`);
    const words=await prompts.english(said,{post,ticket,renew,about},s.cancel.signal,true);
    await s.calm();
    if(active!==s || s.spoken()!==said || !wanted(said,true))return;
    if(!s.replace(words,true))throw new Error();
    s.translation=prompts.chinese(said)?"translated":"polished";
    turned(said,s.spoken());
  }
  function stop(immediate=false,away=false){
    const s=active;
    if(!s)return Promise.resolve(false);
    if(immediate || s.began==null){finish(s,"","cancel");return s.done;}
    if(!s.stopping){
      s.stopping="draining";
      clearTimeout(s.timer);
      label(tr`Finishing…`);
      hint(tr`Finishing the last sentence…`);
      const end=()=>{
        if(active!==s)return;
        release(s);
        if(s.voiced)cut(s);
        s.stopping="ended";
        const limit=()=>{s.slept=document.hidden;s.limit=setTimeout(()=>s.lost||s.slept||document.hidden?limit():finish(s,tr`Recognition timed out. Text may be incomplete. Check the draft.`),20000);};
        limit();
        pump(s);
      };
      // The last syllable is still on its way from the sound card, unless the page is already hidden or the audio was cut off.
      if(away || document.hidden || s.context.state==="interrupted" || s.stream?.getAudioTracks()[0]?.readyState==="ended")end();
      else setTimeout(end,250);
    }
    return s.done;
  }
  async function start(){
    if(active)return;
    if(!navigator.mediaDevices?.getUserMedia || !window.AudioWorkletNode){
      hint(tr`Recording unsupported. Nothing recorded. Use a browser that supports recording.`);
      return;
    }
    // Create and wake the context inside the click, before any wait, or the browser keeps it suspended.
    const s=active={context:new AudioContext(),cancel:new AbortController(),blocks:[],queue:[],
      get heard(){return this.top>QUIET || !!this.switched;},review:new Set(),
      opened:[],total:0,heardAll:[],touched:false,lost:0,words:false,edits:0,quiet:0,device:tr`System default`,voiced:0,silent:0,seen:0,peak:0,top:0,recent:0,frames:0,pieces:0,inputs:0,spares:[]};
    s.done=new Promise(resolve=>{s.resolve=resolve;});
    // [from,end) holds the words of the piece still being recognized. Everything else belongs to the owner.
    const line=text.value.lastIndexOf("\n",text.selectionStart-1)+1;
    if(text.value.startsWith(phrases.picture,line)){
      // Speak after a picture verdict, never inside it. One that ends in a colon waits for the comment.
      const stop=(text.value.indexOf("\n",line)+1||text.value.length+1)-1;
      text.setRangeText(/[\uff1a:]/.test(text.value[stop-1])?"":"\n",stop,stop,"end");
    }
    let from=text.selectionStart,end=text.selectionEnd,last=text.value,shown=0,clipped=false,composing=false,waiting=[],first=from;
    s.settle=()=>{from=end;shown=0;};
    s.reconcile=()=>{
      const now=text.value;
      if(now===last)return;
      let head=0,tail=0;
      const least=Math.min(now.length,last.length);
      while(head<least && now[head]===last[head])head++;
      while(tail<least-head && now[now.length-1-tail]===last[last.length-1-tail])tail++;
      const oldEnd=last.length-tail,delta=now.length-last.length;
      last=now;
      if(oldEnd<=first)first+=delta;
      else{if(head<first)first=head;if(head<end)s.touched=true;}
      if(oldEnd<=from){from+=delta;end+=delta;return;}
      if(head>=end)return;
      // The words on screen were corrected by hand. Keep them and listen on from the sound that followed.
      if(clipped)s.full=true;
      // A timed cut may have moved part of this preview into the next piece.
      for(const piece of s.queue){
        if(!shown || !piece.blocks)break;
        shown-=piece.blocks.splice(0,shown).length;
        piece.trimmed=true;
      }
      if(shown || !s.queue.length){
        s.blocks.splice(0,shown);
        s.seen=0;
        s.voiced=s.blocks.filter(b=>b.level>QUIET).length;
      }
      s.edits++;
      from=end=Math.min(now.length,Math.max(head,end+delta));
      shown=0;
    };
    // Only the live preview can be overwritten by the next reply.
    function write(start,next,preview=false){
      const follow=text.selectionStart===end && text.selectionEnd===end;
      text.setRangeText(next,start,end,follow?"end":"preserve");
      end=start+next.length;
      if(!preview)from=end;
      last=text.value;
      text.dispatchEvent(new Event("input"));
      if(preview && follow)text.scrollTop=text.scrollHeight;
    }
    s.spoken=()=>text.value.slice(first,end);
    s.replace=(words,translated=false)=>{
      const old=s.spoken(),next=between(text.value.slice(0,first),words).slice(first);
      if(text.value.length-old.length+next.length>text.maxLength)return false;
      if(!translated && next===old)return false;
      write(first,next);
      return true;
    };
    // A reference to what the owner is looking at gets its own line. Reading the whole again would lose it.
    s.insert=line=>{
      s.settle();
      const before=text.value.slice(0,end),next=(before && !before.endsWith("\n")?"\n":"")+line;
      if(text.value.length+next.length>text.maxLength){s.full=true;return;}
      text.setRangeText(next,end,end,"end");
      from=end=end+next.length;
      last=text.value;
      s.touched=true;
      text.dispatchEvent(new Event("input"));
    };
    // Never touch the box in the middle of a pinyin or kana composition.
    s.calm=async()=>{
      if(composing)await new Promise(resolve=>waiting.push(resolve));
      s.reconcile();
    };
    s.show=(words,count=0,piece)=>{
      if(piece)piece.words=words;
      // A short prefix alone can leave out a whole instruction from the preview.
      // A timed cut can put the end of the preview in the next piece.
      if(piece && shown && shown<=piece.blocks.length){
        const preview=text.value.slice(from,end).trim();
        const prefix=words.trim().replace(/[.!?\u3002\uff01\uff1f]+$/u,"").trimEnd();
        if(prefix && preview.toLowerCase().startsWith(prefix.toLowerCase()) && !looping(preview) && !better(preview,words))
          return s.review.add("partial");
      }
      // Silence cannot replace a selection or confirm a preview for direct send.
      if(!words.trim()){
        // Every recording ends with the tap on the button and some room noise. Only sound as long and as loud
        // as a word may be one that was lost.
        const loud=piece?.blocks.filter(b=>b.level>Math.max(QUIET,s.top*.2)).length;
        if(piece && (shown||seconds(s,loud)>=.3))s.review.add("unconfirmed");
        return;
      }
      if(piece && looping(words))s.review.add("loop");
      shown=count;
      const spoken=between(text.value.slice(0,from),words).slice(from),room=text.maxLength-text.value.length+end-from;
      clipped=spoken.length>room;
      if(piece && clipped)s.full=true;
      s.words=true;
      const next=spoken.slice(0,room);
      if(next!==text.value.slice(from,end))write(from,next,true);
    };
    const watch=new AbortController(),on=(kind,run)=>text.addEventListener(kind,run,{signal:watch.signal});
    on("compositionstart",()=>{composing=true;});
    on("compositionend",()=>{composing=false;s.reconcile();for(const go of waiting.splice(0))go();});
    on("input",()=>{if(!composing)s.reconcile();});
    on("quote",e=>{
      if(s.stopping)return;
      e.preventDefault();
      if(s.voiced)cut(s);
      s.queue.push({line:e.detail});
      pump(s);
    });
    // Hiding the Windows app puts it away in the tray. Stop even in forms without a chat listener.
    // A tablet can have a mouse too. In a desktop browser one may switch tabs while speaking.
    const away=()=>{
      if(active!==s)return;
      if(s.stopping)release(s);  // Even during the 250 ms wait for the last syllable.
      else stop(false,true);
    };
    document.addEventListener("visibilitychange",()=>{
      if(!document.hidden)return;
      s.slept=true;
      s.lost=0;
      if(desktop||tablet||matchMedia("(pointer:coarse)").matches)away();
    },{signal:watch.signal});
    if(tablet)document.addEventListener("hubpause",away,{signal:watch.signal});
    addEventListener("pagehide",()=>stop(true),{signal:watch.signal});
    const interrupted=()=>{
      if(active!==s || s.stopping==="ended")return;
      s.review.add("missed");
      stop();
    };
    s.context.addEventListener("statechange",()=>{if(s.context.state==="interrupted")interrupted();},{signal:watch.signal});
    s.watchTrack=stream=>{
      const track=stream?.getAudioTracks()[0];
      if(track?.readyState==="ended")interrupted();
      else track?.addEventListener("ended",()=>{if(s.stream?.getAudioTracks()[0]===track)interrupted();},{signal:watch.signal});
    };
    s.done.then(()=>watch.abort());
    mic.setAttribute("aria-pressed","true");
    label(tr`Cancel`);
    controls();
    hint(tr`Turning on the microphone…`);
    try{
      let waking=true;
      const wake=s.context.resume().finally(()=>{waking=false;});
      wake.catch(()=>{});
      // Keep the click for waking audio. Never queue a recording behind another tab.
      if(navigator.locks){
        const mine=await new Promise((done,fail)=>{
          navigator.locks.request(MIC,{ifAvailable:true},lock=>{
            done(!!lock);
            return lock&&s.done;
          }).catch(fail);
        });
        if(active!==s)return;
        if(!mine)return finish(s,blocked.NotReadableError);
      }
      let saved=remembered;
      try{saved=saved||localStorage.getItem(MIC);}catch{/* Use the default input. */}
      if(saved)s.stream=await open(s,{...voice,deviceId:{exact:saved}}).catch(error=>{
        if(error.name==="NotAllowedError")throw error;
        return null;
      });
      s.known=!!s.stream;
      if(active!==s)return;
      s.stream=s.stream||await open(s,voice);
      if(active!==s){release(s);return;}
      s.device=name(s.stream);
      s.watchTrack(s.stream);
      if(active!==s)return;
      // A stalled module or a silent audio thread sends no blocks to the idle timer.
      const watchFrames=()=>{
        const frames=s.frames;
        s.watchdog=setTimeout(()=>{
          if(active!==s || s.stopping)return;
          if(s.frames!==frames)watchFrames();
          else finish(s,tr`Recording stopped because no microphone data arrived. Check the draft and try again.`);
        },10000);
      };
      watchFrames();
      await s.context.audioWorklet.addModule("/recorder.js");
      if(active!==s)return;
      if(s.context.state==="interrupted"){stop();return;}
      if(s.context.state!=="running"){
        // WebKit can leave resume() unsettled after an interruption or expired click.
        let timer,off;
        try{
          await Promise.race([waking?wake:s.context.resume(),new Promise((resolve,reject)=>{
            off=resolve;
            s.cancel.signal.addEventListener("abort",off,{once:true});
            timer=setTimeout(()=>reject(new DOMException("resume timed out","TimeoutError")),4000);
          })]);
        }finally{clearTimeout(timer);s.cancel.signal.removeEventListener("abort",off);}
      }
      if(active!==s)return;
      if(s.context.state==="interrupted"){stop();return;}
      if(s.context.state!=="running")throw new DOMException("resume failed","InvalidStateError");
      s.node=listen(s,s.stream,data=>hear(s,data));
      s.began=performance.now();
      label(tr`Stop recording`);
      hint(tr`You can speak now.`);
      controls();
      // Exact silence means a muted or switched-off microphone. A live one always has some noise.
      s.timer=setTimeout(()=>{
        const look=()=>search(s).catch(()=>{});
        if(s.top<.00005)look();
        else s.timer=setTimeout(look,1700);
      },800);
      navigator.mediaDevices.enumerateDevices().then(all=>{s.inputs=all.filter(d=>d.kind==="audioinput").length;},()=>{});
    }catch(err){
      finish(s,blocked[err.name]||tr`Microphone did not open. Nothing recorded. Try again.`,"microphone-"+err.name);
    }
  }
  return {current,listening,start,stop};
}
