// What the server's clock says, learned from the date of its answers. The clock of a phone or tablet is often wrong.
// Two ways to count on until the next answer, and the later one is right: the counter of the browser may stand still while the device sleeps,
// and the device's own clock can be set back. HTTP dates are whole seconds, and a slow answer never turns the time back.
let counted,offset;
export const serverNow=()=>counted===undefined?Date.now():Math.max(counted+performance.now(),offset+Date.now());
export function syncClock(response){
  const sent=Date.parse(response.headers?.get?.("Date"));
  if(!Number.isFinite(sent))return;
  counted=Math.max(counted??-Infinity,sent-performance.now());
  offset=sent-Date.now();
}
