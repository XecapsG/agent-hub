// After boot.js has chosen the language: the answers and the words of the other language first, then the page itself.
(async()=>{
  const {ALONE}=globalThis,script=(src,type)=>new Promise((done,fail)=>{
    const node=Object.assign(document.createElement("script"),{src,onload:done,onerror:fail});
    if(type)node.type=type;
    document.head.append(node);
  });
  const parsed=document.readyState==="loading"?new Promise(done=>addEventListener("DOMContentLoaded",done)):null;
  await Promise.all([ALONE.open(),ALONE.words[ALONE.language()]?script(ALONE.words[ALONE.language()]):null,parsed]);
  const {told}=ALONE,make=(tag,cls,...children)=>{const node=document.createElement(tag);node.className=cls;node.append(...children);return node;};
  // One line that says what this is. The mark beside the name brings it back.
  const close=make("button","",told("close")),again=make("button","soft",told("again"));
  const note=make("div","alone-note",make("p","",told("note")),again,close);
  note.setAttribute("role","note");
  close.type=again.type="button";
  const NOTED=document.documentElement.dataset.hub+"-noted",show=on=>{note.hidden=!on;try{sessionStorage.setItem(NOTED,on?"":"1");}catch{/* It shows again after a reload. */}};
  close.onclick=()=>show(false);
  again.onclick=()=>ALONE.again();
  try{note.hidden=sessionStorage.getItem(NOTED)==="1";}catch{/* It shows. */}
  document.body.append(note);
  for(const [place,kind] of [["#home small","in"],["body","out"]]){
    const mark=make(kind==="in"?"i":"button","demo-mark "+kind,told("mark"));
    mark.title=told("about");
    mark.onclick=event=>{event.stopPropagation();show(note.hidden);};
    document.querySelector(place).append(mark);
  }
  await script("ultra.js","module");
  // What is needed only after a click comes when the page stands.
  (globalThis.requestIdleCallback||setTimeout)(()=>ALONE.more());
})();
