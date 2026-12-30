// Stop beside Send, while an answer runs that the program behind the chat can end. What was written stays, and the draft too.
import {say,tr} from "./lang.js";
const AGAIN=10000;  // After this long without an effect the button can be used again.
export function stopButton(button,{post,take,check,hint,controls}){
  let shown="",asked="",confirmed=false,timer,attempt=0;
  button.onclick=async()=>{
    const turn=shown,ticket=turn&&take();
    if(!ticket)return;
    const mine=++attempt;
    asked=turn;confirmed=false;
    clearTimeout(timer);
    timer=setTimeout(()=>{asked="";controls();},AGAIN);
    controls();
    hint(tr`Stopping…`);
    try{
      const res=await post("stop",{ticket,expectedTurn:turn},AbortSignal.timeout?.(15000)),data=await res.json();
      if(!res.ok)throw new Error(say(data?.error,tr`Stop unconfirmed. Check the chat and press again only if the same turn is still running.`));
      if(mine===attempt&&asked===turn){
        confirmed=data.stopped===true;
        if(confirmed&&data.turn===turn&&/^m\d+$/.test(turn)){
          const id=turn.slice(1);
          hint(data.waitingNote?tr`Stop requested for message #${id}. Note #${data.waitingNote} is waiting separately.`:tr`Stop requested for message #${id}. Waiting for confirmation.`);
        }
      }
    }catch(err){
      if(mine!==attempt)return;
      asked="";
      hint(err.name==="Error"?err.message:tr`Stop unconfirmed. Check the chat and press again only if the same turn is still running.`);
    }
    check();
  };
  // `turn`: the running one, or nothing. `told`: the conversation itself says who has stopped it.
  return (turn,free,told)=>{
    if(asked&&turn!==asked){asked="";hint(told||turn||!confirmed?"":tr`Stopped by you.`,true);}
    shown=turn;
    if(button.hidden!==!turn)button.hidden=!turn;
    const off=!free||!!asked;
    if(button.disabled!==off)button.disabled=off;
  };
}
