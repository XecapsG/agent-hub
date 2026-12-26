// What the server's clock says, learned from the date of its answers. The clock of a phone or tablet is often wrong.
// Two ways to count on until the next answer, and the later one is right: the counter of the browser may stand still while the device sleeps,
// and the device's own clock can be set back. HTTP dates are whole seconds, so allow for rounding.
let counted,offset,earlier;
export const serverNow=()=>counted===undefined?Date.now():Math.max(counted+performance.now(),offset+Date.now());
export function syncClock(response,started){
  if(response.ok===false||Number(response.headers?.get?.("Age"))>0)return;
  const sent=Date.parse(response.headers?.get?.("Date"));
  if(!Number.isFinite(sent))return;
  const now=performance.now(),next=sent-now,wall=Date.now();
  // Time the trip on the wall clock. A reply may have waited through sleep.
  // Even before the first sample, a trip longer than the page has been awake is suspect.
  const trip=wall-started;
  if(trip>2000&&(counted!==undefined||trip>now+2000)&&sent<serverNow()-2000)return;
  // One delayed reply cannot set the clock back. Confirm a correction with
  // a later request whose Date advanced at the same pace.
  if(next<counted-2000){
    if(started>=earlier?.at&&sent>earlier.sent&&Math.abs(next-earlier.value)<2000){
      counted=next;
      earlier=undefined;
    }else if(!earlier||Math.abs(next-earlier.value)>=2000)earlier={at:wall,sent,value:next};
  }else{
    counted=Math.max(counted??-Infinity,next);
    earlier=undefined;
  }
  offset=sent-wall;
}
