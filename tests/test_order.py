"""Slow replies after the owner moves to another form."""
import shutil
import unittest

import test_pages
from hub.server import STATIC


@unittest.skipUnless(shutil.which("node"), "needs node")
class Order(unittest.TestCase):
    run_js = test_pages.PageBehaviourTests.run_js

    def test_project_quick_form(self):
        result = self.page(r'''
Object.assign(info,{controllers:["claude","codex"],codexEfforts:["low","medium"],review:{holder:"claude",number:5,available:true}});
const sent=[];
env.setFetch(async(_,opts)=>{
  const b=JSON.parse(opts.body);
  if(b.op==="submit")sent.push([b.title,b.folder,b.fresh,b.controller,b.model,b.effort,b.reviewShift]);
  return env.json(info);
});
const form=await open(), more=form.querySelector("details");
const advanced=Array.from(more?.querySelectorAll("input,select")||[],e=>e.name);
const quick=[!!more&&!more.open,form.elements.name.required,advanced];
form.elements.title.value="Blue Map";
form.elements.purpose.value="Draw it";
form.oninput();
await form.onsubmit(new Event("submit"));
sheet.close();
const next=await open();
next.elements.title.value="\u661f\u7a7a";
next.elements.purpose.value="Draw it";
next.elements.controller.value="codex";
next.oninput();
await next.onsubmit(new Event("submit"));
console.log(JSON.stringify([quick,...sent]));
''')
        quick, first, second = result
        self.assertEqual(quick, [True, False, ["folder", "name", "model", "effort"]])
        self.assertEqual(first, ["Blue Map", "blue-map", True, "claude", "m", "medium", 5])
        self.assertRegex(second[1], "^[a-z][a-z0-9-]{0,23}$")
        self.assertEqual(second[2:], [True, "codex", "codex", "medium", 5])

    def test_project_missing_folder_and_private_review(self):
        result = self.page(r'''
Object.assign(info,{controllers:["claude","codex"],codexEfforts:["medium"],folders:["Old work"],claudeOnly:["Old work"],
  review:{holder:"codex",number:4,available:true}});
env.setFetch(async()=>env.json(info));
const first=await open(),fields=first.elements;
fields.folder.value="Old work";first.oninput();
const blocked=first.querySelector(".primary").disabled;
sheet.close();info.folders=[];
const next=await open();
console.log(JSON.stringify([blocked,next.elements.folder.value,next.querySelector(".primary").disabled,!!next.querySelector("details")?.open]));
''')
        self.assertEqual(result, [True, "Old work", True, True])

    def test_project_original_only_keeps_chinese_with_translation_on(self):
        self.assertEqual(self.page(r'''
let sent,translations=0;
info.originalOnly=true;
env.setFetch(async(url,opts)=>{
  const b=JSON.parse(opts.body);
  if(b.op==="submit")sent=b;
  if(url.endsWith("/voice"))translations++;
  return env.json(info);
});
const form=await open();type(form,"Map");
form.elements.purpose.value="\u5730\u56fe";form.oninput();
const offered=!!form.querySelector(".tongue");
await form.onsubmit(new Event("submit"));
console.log(JSON.stringify([sent.purpose,translations,offered]));
''', prompts="en"), ["\u5730\u56fe", 0, False])

    def test_project_lost_submit_and_poll(self):
        result = self.page(r'''
const signals=[];
env.setFetch(async(_,opts)=>{
  const b=JSON.parse(opts.body);
  if(b.op==="progress")throw Error("offline");
  if(b.op)signals.push(!!opts.signal);
  if(b.op==="submit")throw Error("offline");
  return env.json(info);
});
const form=await open();type(form,"Map");
let message="";
try{await form.onsubmit(new Event("submit"));}catch(e){message=e.message;}
env.runTimers(t=>t.ms===4000);await env.flush();
console.log(JSON.stringify([signals,message,read("new-project").title,panel.querySelector(".project-status")?.textContent]));
''')
        self.assertEqual(result[0], [True, True])
        self.assertIn("Submitted projects", result[1])
        self.assertEqual(result[2], "Map")
        self.assertTrue(result[3])

    def test_project_counts_toward_reload_check_before_pagehide(self):
        self.assertEqual(self.page('''
env.setFetch(async()=>env.json(info));
const {kept}=await import("./drafts.js");
const form=await open(), save=localStorage.setItem;
localStorage.setItem=function(key,value){
  if(key.endsWith("/new-project"))throw Error("full");
  save.call(this,key,value);
};
type(form,"Map");
sheet.close();
const allowed=kept();
localStorage.setItem=save;
console.log(JSON.stringify([allowed,kept(),read("new-project")?.title]));
'''), [False, True, "Map"])

    def test_original_after_clock_correction(self):
        self.assertEqual(self.page(r'''
const {tongue,promptSwitch}=await import("./prompts.js");
const [button]=promptSwitch("host"),text=document.createElement("textarea"),swap={};
button.onclick();button.onclick();
const earlier=Date.now()-3600000;
Date.now=()=>earlier;
const original="\u5730\u56fe";
text.maxLength=16000;
text.value="Map";
const field=tongue({text,swap,about:"host",ticket:()=>"t",post:async()=>env.json({text:"Map"})});
field.turned(original,text.value);
swap.onclick();
await field.ready();
const kept=field.words()===original;
button.onclick();button.onclick();
await field.ready();
console.log(JSON.stringify([kept,field.words()]));
''', prompts="en"), [True, "Map"])


    def page(self, script, prompts=""):
        return self.run_js(("newproject.js", "shift.js", "views.js", "prompts.js", "drafts.js",
                            "ui.js", "lang.js", "shown.js"), {
            "targets.js": 'export const targets=[{id:"host",name:"Host"}],providers=[];',
            "dictation.js": "export const dictation=()=>({current:()=>false,stop(){}});",
        }, '''
import {setup} from "./dom.js";
const env=setup({lang:"en",hub:"hub",prompts:"''' + prompts + '''"}), gate=env.defer();
const {ready,read}=await import("./drafts.js");
await ready;
const {newProject}=await import("./newproject.js");
const {shiftDialog}=await import("./shift.js");
const sheet=document.createElement("dialog"),panel=document.createElement("div");
sheet.append(panel);document.body.append(sheet);
const modal=(_,html)=>{panel.innerHTML=html;if(!sheet.open)sheet.showModal();};
const opts={sheet,panel,modal,guarded:f=>f,toast(){},filed(){}};
const info={folders:[],models:{m:"Model"},efforts:["medium"],items:[]};
const open=async()=>{
  await newProject(opts);
  return panel.querySelector("form");
};
const type=(form,title)=>{
  Object.assign(form.elements.title,{value:title});
  form.elements.name.value="example";
  form.elements.purpose.value="Example app";
  form.oninput();
};
env.setFetch(()=>gate.promise);
''' + script)

    def test_mcp_focus_after_attach(self):
        out = self.run_js(("mcp.js", "lang.js", "ui.js"), {}, '''
import {setup,El} from "./dom.js";
const env=setup(),seen=[];
globalThis.CSS={escape:String};
globalThis.requestAnimationFrame=fn=>setTimeout(fn);
El.prototype.scrollIntoView=function(){if(this.isConnected)seen.push(this.dataset.space);};
const projects=["one","two"].map(space=>({space,title:space,running:[],servers:[],commands:{}}));
projects.push({space:"three",title:"Three",private:true});
env.setFetch(async()=>env.json({projects}));
const {mcpPage}=await import("./mcp.js");
for(const space of ["two","three"]){
  document.body.append(await mcpPage(space));
  env.runTimers();
}
console.log(JSON.stringify(seen));
''')
        self.assertEqual(out, ["two", "three"])

    def test_old_tab_keeps_the_other_chats_character(self):
        code = (STATIC/"helper.js").read_text()
        prefs = code[code.index("  const mine="):code.index("  // A session that")]
        events = code[code.index("      const bind="):code.index("      box.append(fold(")]+code[code.index("        feel.onchange"):code.index("        sound.onchange")]
        self.assertEqual(self.page('''
const KEY="helper",DESKTOP=false,paint=()=>{};
function tab(id){
''' + prefs + '''
  const feel={},picks=[{dataset:{cast:id},value:"whale"}];
''' + events + '''
  bind({querySelectorAll:()=>picks});
  return {pick:picks[0].onchange,feel,mine};
}
const first=tab("map"),second=tab("host");
first.pick();
second.feel.value="off";
second.feel.onchange();
second.pick();
const {cast,feel}=tab("map").mine;
console.log(JSON.stringify([cast,feel]));
'''), [{"map":"whale","host":"whale"}, "off"])

    def test_page_change_keeps_the_latest_shared_chat(self):
        code = (STATIC/"floating.js").read_text()
        read = code[code.index("function read("):code.index("export function startFloating")]
        prefs = code[code.index("  const spot="):code.index("  if(!find(spot.target))")]
        keep = code[code.index("  function keep("):code.index("  const share=")]
        opened = code[code.index("  function open("):code.index("  function shut(")]
        self.assertEqual(self.page('''
{const KEY="floating",find=()=>true,place=()=>{},space="host";
''' + read + '''
function tab(sessionStorage){
''' + prefs + keep + opened + '''
  return {open,keep,spot};
}
const one=new Map(),two=new Map();
for(const s of [one,two]){s.getItem=s.get;s.setItem=s.set;}
const a=tab(one),b=tab(two);
a.open("map");b.open("host");a.keep();
console.log(JSON.stringify([tab(one).spot.target,tab(two).spot.target,tab({}).spot.target]));}
'''), ["map","host","host"])

    def test_sign_in_files_go_to_codex_only_when_ticked(self):
        self.assertEqual(self.page('''
const sent=[];
env.setFetch(async (url,opts)=>{const body=JSON.parse(opts.body);sent.push(body);
  return env.json(body.op==="form"?{stops:[],signedIn:"ready",login:"ready",number:4,keys:["private/<b>.key",".env"]}:{holder:"codex"});});
const go=async tick=>{
  await shiftDialog({target:"map",done(){}},opts);
  const boxes=[...panel.querySelectorAll(".keys input")];
  if(tick)boxes[1].checked=true;
  await panel.querySelector(".primary").onclick();
  return [boxes.map(b=>b.value),sent.at(-1)];
};
console.log(JSON.stringify([await go(false),await go(true)]));
'''), [[["private/<b>.key", ".env"], {"target": "map", "op": "codex", "number": 4}],
          [["private/<b>.key", ".env"], {"target": "map", "op": "codex", "number": 4, "keys": [".env"]}]])

    def test_shift_failure_belongs_to_loading_dialog(self):
        self.assertEqual(self.page('''
const problems=[];
const start=()=>shiftDialog({target:"host"},opts).catch(e=>problems.push(e.message));
const pending=start();
sheet.close();modal("Other","<p>Other</p>");
gate.resolve(env.json({error:"Unavailable"},500));
await pending;
const before=[panel.textContent,problems.length];
await start();
console.log(JSON.stringify([before,panel.textContent,problems]));
'''), [["Other", 0], "", ["Connection failed. Result unknown. Check the chat."]])

    def test_old_project_translation_cannot_change_original_words(self):
        self.assertEqual(self.page(r'''
let submitted;
env.setFetch(async (url,opts)=>{
  const body=JSON.parse(opts.body);
  if(body.op==="form")return env.json(info);
  if(body.op==="submit"){submitted=body;return env.json(info);}
  return url.endsWith("/voice")?gate.promise:env.json({ticket:"test"});
});
const first=await open();type(first,"One");
first.elements.purpose.value="\u5730\u56fe";first.oninput();
const pending=first.onsubmit(new Event("submit"));
await env.flush();sheet.close();
const next=await open();type(next,"Two");
next.elements.purpose.value="Map routes";next.oninput();
gate.resolve(env.json({text:"Map"}));await pending;
await next.onsubmit(new Event("submit"));
console.log(JSON.stringify([submitted.purpose,submitted.said??null]));
''', prompts="en"), ["Map routes", None])

    def test_shift_cannot_replace_next_dialog(self):
        self.assertTrue(self.page('''
const pending=shiftDialog({target:"host"},opts);
sheet.close();modal("Other","<p>Other</p>");
gate.resolve(env.json({stops:[],signedIn:"Offline"}));
await pending;
console.log(JSON.stringify(panel.textContent==="Other"));
'''))

    def test_project_cannot_replace_next_dialog(self):
        self.assertTrue(self.page('''
const pending=open();
sheet.close();modal("Other","<p>Other</p>");
gate.resolve(env.json(info));await pending;
console.log(JSON.stringify(panel.textContent==="Other"));
'''))

    def test_project_saved_after_return(self):
        self.assertEqual(self.page('''
env.setFetch(async (url,opts)=>JSON.parse(opts.body).op==="form"?env.json(info):gate.promise);
const first=await open();type(first,"First");
const pending=first.onsubmit(new Event("submit"));
await env.flush();sheet.close();
type(await open(),"Next");
gate.resolve(env.json(info));await pending;
window.dispatchEvent(new Event("pagehide"));
console.log(JSON.stringify(read("new-project")?.title??null));
'''), "Next")

    def test_project_progress_before_submit(self):
        self.assertTrue(self.page('''
env.setFetch(async (url,opts)=>{
  const op=JSON.parse(opts.body).op;
  return op==="progress"?gate.promise:env.json(op==="form"?info:{items:[{title:"First",state:"submitted",at:1}]});
});
const form=await open();type(form,"First");
env.runTimers(t=>t.ms===4000);
await form.onsubmit(new Event("submit"));
gate.resolve(env.json(info));await env.flush();
console.log(JSON.stringify(panel.querySelector("#projectList").textContent.includes("First")));
'''))

    def test_resource_retry_uses_the_same_key_and_conflict_refreshes(self):
        import json
        from hub.store import REQUEST_STATES
        self.assertEqual(self.page("const states="+json.dumps(REQUEST_STATES)+";"+'''
const {requests,wireRequests}=await import("./views.js");
const keys=[];
let reloads=0,seen;
env.setFetch(async(url,opts)=>{
  const body=JSON.parse(opts.body);
  if(opts.method==="PATCH"){seen=body.seen;return env.json({error:"Changed"},409);}
  keys.push(body.key);
  throw Error("offline");
});
function mount(){
  document.body.innerHTML='<div id="notice"></div>'+requests({requests:[{id:1,status:states[0]}]});
  wireRequests(async()=>{reloads++;document.querySelector("#notice").textContent="";});
  return document.querySelector("#request-form");
}
let f=mount();
const typeValue=value=>{
  f.elements.purpose.value=value;
  f.elements.purpose.dispatchEvent(new Event("input",{bubbles:true}));
};
typeValue("First");
await f.onsubmit(new Event("submit"));
f=mount();
await f.onsubmit(new Event("submit"));
typeValue("Next");
await f.onsubmit(new Event("submit"));
const box=document.querySelector("[data-request]");
box.value=states[1];
await box.onchange();
console.log(JSON.stringify([!!keys[0],keys[0]===keys[1],keys[1]!==keys[2],seen,box.value,reloads,document.querySelector("#notice").textContent]));
'''), [True, True, True, REQUEST_STATES[0], REQUEST_STATES[0], 1, "Submission unconfirmed. Check the latest record."])

    def test_resource_edit_during_post(self):
        self.assertEqual(self.page('''
const {requests,wireRequests}=await import("./views.js");
document.body.innerHTML='<div id="notice"></div>'+requests({requests:[]});
wireRequests(async()=>{});
const form=document.querySelector("#request-form");
form.reset=()=>{};
const typePurpose=value=>{
  form.elements.purpose.value=value;
  form.elements.purpose.dispatchEvent(new Event("input",{bubbles:true}));
};
typePurpose("First");
const pending=form.onsubmit(new Event("submit"));
typePurpose("Next");
gate.resolve(env.json({}));await pending;
console.log(JSON.stringify(read("request")?.purpose??null));
'''), "Next")

    def test_role_display(self):
        self.assertEqual(self.page('''
const {dutyLine}=await import("./shift.js");
let line;
const show=dutyLine("host",{before:el=>line=el},()=>{},()=>{});
const labels=[],forms=[];
for(const full of [false,true]){
  show({holder:"codex",number:1,offered:true,state:"on",full});
  labels.push(line.children[1].textContent);
  env.setFetch(async()=>env.json({holder:"claude",stops:[],signedIn:"Offline",full}));
  await shiftDialog({target:"host"},opts);
  forms.push(panel.textContent);
}
console.log(JSON.stringify([new Set(labels).size,new Set(forms).size]));
'''), [2, 2])

    def test_form_already_has_a_stand_in(self):
        self.assertEqual(self.page('''
let seen;
env.setFetch(async()=>env.json({holder:"codex",number:1,offered:true,stops:[]}));
await shiftDialog({target:"host",done:d=>seen=d.holder},opts);
console.log(JSON.stringify([seen,sheet.open,!!panel.querySelector(".primary")]));
'''), ["codex", False, False])

    def test_late_status_cannot_undo_a_shift_or_hide_the_skip_button(self):
        self.assertTrue(self.page('''
const {dutyLine}=await import("./shift.js");
let line;
const show=dutyLine("host",{before:el=>line=el},()=>{},()=>{});
const duty={holder:"codex",number:1,offered:true,state:"ending"};
show(duty);
const skip=line.children[2].textContent;
show({...duty,state:"on"});
const kept=line.children[2].textContent===skip;
show({...duty,holder:"claude",number:2,state:"asked"});
show(duty);
console.log(JSON.stringify(kept&&line.dataset.holder==="claude"));
'''))

    def test_only_the_skip_button_can_cut_short_the_brief(self):
        self.assertEqual(self.page('''
const {dutyLine}=await import("./shift.js");
let line;
const show=dutyLine("host",{before:el=>line=el},()=>{},()=>{});
const duty={holder:"codex",number:1,offered:true,state:"on"},ops=[];
show(duty);
env.setFetch(async(_,o)=>{
  ops.push(JSON.parse(o.body).op);
  return env.json({...duty,state:"ending"});
});
await line.children[2].onclick();
await line.children[2].onclick();
console.log(JSON.stringify(ops));
'''), ["claude", "finish"])

    def test_shift_completion_spares_next_dialog(self):
        self.assertTrue(self.page('''
env.setFetch(async (url,opts)=>JSON.parse(opts.body).op==="form"?env.json({stops:[],signedIn:"Offline"}):gate.promise);
await shiftDialog({target:"host",done(){}},opts);
const button=panel.querySelector(".primary"),pending=button.onclick({currentTarget:button});
sheet.close();modal("Other","<p>Other</p>");
gate.resolve(env.json({}));await pending;
console.log(JSON.stringify(sheet.open));
'''))

    def test_agent_cannot_replace_next_dialog(self):
        source = (STATIC/"ultra.js").read_text()
        block = source[source.index("async function chooseAgent()"):source.index("function askNew(")]
        self.assertTrue(self.page(block + '''
AbortSignal.timeout=()=>undefined;
const space="host",post=()=>gate.promise,checkProviders=()=>{},gathered=ready,tr=s=>s[0];
const patience=()=>undefined,projects={host:"Host"}, makers={},face=()=>"",esc=String,empty=String,say=String,providerState=()=>"";
const pending=chooseAgent();
sheet.close();modal("Other","<p>Other</p>");
gate.resolve({private:true});await pending;
console.log(JSON.stringify(panel.textContent==="Other"));
'''))

    def task(self, script):
        source = (STATIC/"ultra.js").read_text()
        block = source[source.index('  const text=$("#draft"),recipient='):source.index("function ownWords(")]
        return self.page('''
const $=s=>document.querySelector(s), draft=new Map(),msgKey="task/host/1",roles=[];
const tr=s=>s[0],sendKeys=()=>{},guarded=f=>f,receiptText=()=>"",load=()=>{};
let saved,translate=async()=>{},submit=()=>gate.promise;
const write=(key,v)=>saved=v?.text,forget=()=>saved=null;
const ownWords=(s,text)=>({ready:translate,words:()=>text.value,said:()=>null});
const t={id:"1",space:"host",revision:1};
function mount(){
  document.body.innerHTML='<form id="compose"><textarea id="draft"></textarea><select id="target"></select><span id="context"></span><button id="plus"></button><button id="revise" type="button"></button><span id="receipt"></span></form>';
  const formDraft=draft.get(msgKey)||{text:"First",recipient:"",action:"message"};
  draft.set(msgKey,formDraft);
''' + block + '''
const send=()=>$("#compose").onsubmit(new Event("submit"));
const edit=()=>{$("#draft").value="Next";$("#draft").dispatchEvent(new Event("input"));};
''' + script)

    def test_task_reply_keeps_newer_draft(self):
        self.assertEqual(self.task('''
mount();const pending=send();await env.flush();
mount();edit();
gate.resolve({id:"1"});await pending;
console.log(JSON.stringify(saved??null));
'''), "Next")

    def test_task_translation_after_return(self):
        self.assertEqual(self.task('''
translate=()=>gate.promise;
const posted=[];submit=async(s,data)=>{posted.push(data.message);return {id:"1"};};
mount();const pending=send();
mount();edit();
gate.resolve();await pending;
console.log(JSON.stringify([posted,saved??null]));
'''), [[], "Next"])

    def test_consult_handoff_keeps_the_whole_question_only(self):
        source = (STATIC/"ultra.js").read_text()
        start = source.index('  if($("#promote"))')
        block = source[start:source.index('  const text=$("#draft");', start)]
        self.assertEqual(self.page(r'''
const button={},$=()=>button,proposals=[],tr=(parts,topic)=>topic;
const propose=(space,topic)=>proposals.push([space,topic]);
const t={space:"map",messages:[{text:"Check the files\nKeep the originals"},{text:"Reply"}],draft:"Next"};
''' + block + '''
button.onclick();
console.log(JSON.stringify(proposals));
'''), [["map", "Check the files\nKeep the originals"]])

    def test_consult_cannot_take_over_after_translation(self):
        source = (STATIC/"ultra.js").read_text()
        block = source[source.index('  const text=$("#draft");', source.index("function consult(t)")):source.index("const former=")]
        self.assertEqual(self.page('''
const $=s=>document.querySelector(s),sendKeys=()=>{},ownWords=()=>({
  ready:()=>gate.promise,words:()=>"First"
}),guarded=f=>f,tr=s=>s[0],stayAsked=()=>{},uid=()=>"id";
const t={draft:"First",messages:[],space:"host"},current="elsewhere",rail=()=>{};
let draws=0;
const consult=()=>draws++,post=async()=>({}),askedAt=()=>"room",toast=()=>{};
function mount(){
  document.body.innerHTML='<form id="compose"><textarea id="draft"></textarea></form>';
''' + block + '''
mount();
const pending=$("#compose").onsubmit(new Event("submit"));
document.body.replaceChildren();
gate.resolve();await pending;
console.log(JSON.stringify([draws,t.draft]));
'''), [0, "First"])

    def test_settings_reply_spares_next_dialog(self):
        source = (STATIC/"ultra.js").read_text()
        menus = source[source.index("function menu("):source.index("function coordinate(")]
        consult = source[source.index("function consult(t)"):source.index("  const thread=t.messages")]
        self.assertEqual(self.page(menus + consult + '''
}
const space="one",store={},guarded=f=>f,tr=s=>s[0],esc=String,when=String;
const prefs=()=>gate.promise,release=prefs,rail=()=>{},askedAt=()=>"room",current="elsewhere";
let room,draws=0;
const topic=(title,meta,brief,who,menu)=>{room=menu();draws++;};
const t={id:"1",state:"done",space};
const pending=[];
for(const id of ["#pinTask","#move","#archiveTemp"]){
  if(id==="#archiveTemp")consult(t);
  const menu=id==="#archiveTemp"?room:taskMenu(t);
  sheet.showModal();panel.replaceChildren(menu);
  pending.push(menu.querySelector(id).onclick());sheet.close();
}
modal("Other","<p>Other</p>");
gate.resolve();await Promise.all(pending);
console.log(JSON.stringify([sheet.open,draws]));
'''), [True, 1])

    def test_busy_offer_keeps_next_task_message(self):
        self.assertEqual(self.task('''
let offer,quoted;
const toast=(message,fn)=>offer=fn,quote=(space,message)=>{quoted=message;return true;};
submit=async()=>{throw {busy:true};};
mount();await send();edit();offer();
console.log(JSON.stringify([quoted.endsWith("First"),saved]));
'''), [True, "Next"])

    def test_reopened_task_returns_to_message_after_revision(self):
        self.assertEqual(self.task('''
const card=t,taskPath=()=>msgKey,posted=[];
submit=async(s,data)=>{posted.push(data.action);return gate.promise;};
draft.set(msgKey,{text:"Fix the title",recipient:"",action:"revise"});
mount();const pending=send();await env.flush();
mount();gate.resolve({id:"1"});await pending;
const empty=$("#draft").value;
edit();await send();
console.log(JSON.stringify([empty,posted]));
'''), ["", ["revise", "message"]])

    def test_task_action_changed_during_translation(self):
        self.assertEqual(self.task('''
const posted=[];
translate=()=>gate.promise;
submit=async(s,data)=>{posted.push(data.action);return {id:"1"};};
mount();const pending=send();
$("#revise").onclick();
gate.resolve();await pending;
console.log(JSON.stringify([posted,$("#draft").value,draft.get(msgKey).action]));
'''), [[], "First", "revise"])

    def test_second_task_send_still_clears(self):
        self.assertEqual(self.task('''
mount();gate.resolve({id:"1"});await send();
edit();await send();
console.log(JSON.stringify([$("#draft").value,saved??null]));
'''), ["", None])

    def test_brief_follows_last_click(self):
        source = (STATIC/"brief.js").read_text()
        block = source[source.index('  scrollStrip(root.'):source.index("  return root;", source.index("export async function briefPage"))]
        self.assertEqual(self.page('''
const space="host",scrollStrip=()=>{},esc=String,tr=s=>s[0],written=version=>version;
const target={},api=async path=>path.endsWith("/1")?gate.promise:"Second";
let click;
const root={querySelector:()=>target,addEventListener:(_,fn)=>click=fn};
const event=version=>({target:{closest:key=>key==="[data-version]"?{dataset:{version},textContent:version}:null}});
const errors=[],toast=msg=>errors.push(msg);
''' + block + '''
const pending=click(event("1"));
await click(event("2"));
gate.resolve("First");await pending;
console.log(JSON.stringify([target.innerHTML.includes("Second"),errors]));
'''), [True, []])

    def test_report_reopen_shares_pending_list(self):
        source = (STATIC/"reports.js").read_text()
        block = source[source.index('      rest.className="ta-others"'):source.index("      box.append(rest);")]
        self.assertEqual(self.page('''
const rest=document.createElement("details"),space="host",data={others:{total:1}},tr=s=>s[0],line=(_,t)=>t,other=()=>"";
let calls=0;
const api=async()=>{calls++;return calls===1?gate.promise:{tasks:["Second"]};},toast=()=>{};
''' + block + '''
rest.open=true;const first=rest.ontoggle();
rest.open=false;await rest.ontoggle();
rest.open=true;const second=rest.ontoggle();
gate.resolve({tasks:["First"]});await Promise.all([first,second]);
console.log(JSON.stringify([calls,rest.lastElementChild.textContent]));
'''), [1, "First"])

    def test_unavailable_seat_keeps_recovery_visible(self):
        self.assertEqual(self.page('''
const {dutyLine}=await import("./shift.js");
let line;
const show=dutyLine("host",{before:el=>line=el},()=>{},()=>{});
show({holder:"claude",number:0,state:"on",offered:false,needsRestart:true});
const older=!line.hidden&&line.children[2].hidden&&/restart/i.test(line.children[1].textContent);
show({holder:"codex",number:1,state:"asked",offered:true,online:false});
const queued=/start/i.test(line.children[1].textContent);
show({holder:"codex",number:1,state:"ending",offered:true,online:false});
const offlineAction=line.children[2].textContent;
show({holder:"codex",number:1,state:"ending",offered:true,online:true});
const sameAction=offlineAction===line.children[2].textContent;
show({holder:"codex",number:2,state:"blocked",offered:true,full:true});
show({holder:"codex",number:2,state:"on",offered:true,full:true});
console.log(JSON.stringify([older,queued&&sameAction,!line.hidden&&!line.children[2].hidden&&/Claude/.test(line.children[2].textContent),
                           /paused/i.test(line.children[1].textContent)]));
'''), [True]*4)
