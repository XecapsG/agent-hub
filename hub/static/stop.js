// Stop beside Send, while an answer runs that the program behind the chat can end. What was written stays, and the draft too.
import {say,tr} from "./lang.js";
const AGAIN=10000;  // After this long without an effect the button can be used again.
export function stopButton(button,{post,take,check,hint,controls}){
  let shown="",asked="",timer;
  button.onclick=async()=>{
    const turn=shown,ticket=turn&&take();
    if(!ticket)return;
    asked=turn;
    clearTimeout(timer);
    timer=setTimeout(()=>{asked="";controls();},AGAIN);
    controls();
    hint(tr`Stopping…`);
    try{
      const res=await post("stop",{ticket,expectedTurn:turn},AbortSignal.timeout?.(15000)),data=await res.json();
      if(!res.ok)throw new Error(say(data.error)||tr`It is not confirmed that it stopped. Look at the chat, and press again if it still works.`);
    }catch(err){
      asked="";
      hint(err.name==="Error"?err.message:tr`It is not confirmed that it stopped. Look at the chat, and press again if it still works.`);
    }
    check();
  };
  // `turn`: the running one, or nothing. `told`: the conversation itself says who has stopped it.
  return (turn,free,told)=>{
    if(asked&&turn!==asked){asked="";hint(told||turn?"":tr`Stopped by you.`,true);}
    shown=turn;
    button.hidden=!turn;
    button.disabled=!free||!!asked;
  };
}
