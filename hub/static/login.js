// The sign-in page. A link from the terminal or from another device carries its code behind the #, which no server and no log gets
// to see. It is taken out of the address at once and sent only when somebody presses the button, so a program that opens the link
// to look at it does not use it up. controller/door.py is the other end.

// English, or the language chosen in this browser. A stranger may read nothing but this page, so its few Chinese words have a file of
// their own. The switch keeps the choice where boot.js looks for it.
const page=document.documentElement,KEY=page.dataset.hub+"-language",brand=document.title;
let language;
try{language=localStorage.getItem(KEY);}catch{/* Private window. */}
if(!["zh","en"].includes(language))language="en";
let chinese={};
const learn=async()=>{if(language==="zh")chinese=(await import("./login-chinese.js")).default;draw();};
const say=text=>language==="zh"&&Object.prototype.hasOwnProperty.call(chinese,text)?chinese[text]:text,tr=strings=>say(strings[0]);

const form=document.querySelector("form"),words=form.querySelector("p"),box=form.elements.code,button=form.querySelector("button"),said=form.querySelector("output");
const tongues=document.querySelectorAll("nav button");
let wrong="",linked=false;
const known=()=>fetch("/login/known",{cache:"no-store"}).then(r=>r.json()).then(r=>r.known).catch(()=>false);
// What else stands behind the # is the place in the Hub that was asked for.
const enter=()=>location.replace("/ultra"+location.hash);

function read(){
  const code=/^#((?:[0-9a-z]{4}-){2}[0-9a-z]{4})$/i.exec(location.hash)?.[1];
  if(code)history.replaceState(null,"","/login");
  else if(box.value)return;
  box.value=code||"";
  linked=!!code;
  wrong="";
  draw();
}
function draw(){
  page.lang=language==="en"?"en":"zh-CN";
  document.title=tr`Sign in`+" · "+brand;
  document.querySelector("h1").textContent=tr`Sign in`;
  box.setAttribute("aria-label",tr`One-time code`);
  box.hidden=linked;
  button.textContent=linked?tr`Remember this device and sign in`:tr`Sign in`;
  words.innerHTML=linked?tr`This browser will sign you in automatically here.`:
    tr`Signed-in device? Get a link or code under <b>Settings → Devices → Add a device</b>.<br>First time? Run <b>bin/hub login</b> on the server (on Windows <b>bin&#92;hub.cmd login</b>). Open its link.`;
  said.textContent=say(wrong);
  for(const one of tongues)one.setAttribute("aria-pressed",one.value===language);
}
for(const one of tongues)one.onclick=()=>{
  language=one.value;
  try{localStorage.setItem(KEY,language);}catch{/* Private window: for this page only. */}
  draw();learn();
};

box.oninput=()=>{if(wrong)wrong=said.textContent="";};
// Devices copies the whole link. Keep the code here until the owner presses Sign in.
box.onpaste=event=>{
  let text=event.clipboardData?.getData("text/plain").trim()||"";
  text=text.replace(/^(["'])([\s\S]*)\1$/,"$2").trim();
  const prefix=location.origin+"/login#";
  if(text.startsWith(prefix))text=text.slice(prefix.length);
  const code=text.replace(/[\s-]/g,"");
  if(!/^[0-9a-z]{12}$/i.test(code))return;
  event.preventDefault();
  box.value=code.match(/.{4}/g).join("-");
  box.oninput();
};
form.onsubmit=async event=>{
  event.preventDefault();
  const submitted=box.value;
  if(!submitted.trim()){box.focus();return;}
  button.disabled=true;
  wrong="";draw();
  let message,expired=false;
  try{
    const answer=await fetch("/login",{method:"POST",headers:{"Content-Type":"application/json","X-Hub":"1"},body:JSON.stringify({code:submitted.trim()})});
    // Another tab of this browser may have used the same code a moment ago.
    if(answer.ok||await known())return enter();
    message=(await answer.json()).error;
    expired=answer.status===403;
  }catch{message="No reply. Sign-in unconfirmed. Reload the page.";}
  button.disabled=false;
  // A newer link or edit may have arrived while the reply was on its way.
  if(box.value!==submitted)return;
  wrong=["Code invalid, used or expired. Sign-in failed. Get a new code.","Database busy. Result unconfirmed. Reload the page.","Invalid input. Nothing submitted. Check the form entries."].includes(message)?
    message:"No reply. Sign-in unconfirmed. Reload the page.";
  if(expired){linked=false;box.value="";}
  draw();
};
addEventListener("hashchange",read);
// After a link on another website the browser holds the cookie back once. From here it goes along.
// The code goes out of the address first, also when this browser needs none.
read();learn();
known().then(signed=>{
  if(signed)enter();
  else{form.hidden=false;if(!box.hidden)box.focus();}
});
