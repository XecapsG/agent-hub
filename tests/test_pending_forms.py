"""Slow replies after leaving a form or opening a different one."""
import shutil
import unittest

import test_pages
from hub.server import STATIC


@unittest.skipUnless(shutil.which("node"), "needs node")
class PendingForms(unittest.TestCase):
    run_js = test_pages.PageBehaviourTests.run_js

    def test_cancel_rule_can_restore_words_without_overwriting_a_new_draft(self):
        out = self.run_js(("rules.js", "shown.js", "lang.js", "ui.js", "drafts.js", "prompts.js"),
                          {"targets.js": "export const targets=[],providers=[];"}, r'''
import {setup} from "./dom.js";
setup({lang:"en",hub:"hub"});
const {rulesPage}=await import("./rules.js"),{ready,read}=await import("./drafts.js");
await ready;
let back;
const root=rulesPage({items:[],studios:[]},()=>{},(_,undo)=>{back=undo;});
document.body.append(root);
const open=()=>root.querySelector(".primary").onclick();
const form=()=>document.querySelector("dialog form");
function type(words){
  const field=form().elements.body;
  field.value=words;field.dispatchEvent(new Event("input",{bubbles:true}));
}
open();type("Keep this");
form().querySelector("button").onclick();
const cleared=read("rule/new");
back?.();
const restored=form()?.elements.body.value;
form()?.querySelector("button").onclick();
open();type("Later");
back?.();
console.log(JSON.stringify([cleared,restored,read("rule/new")?.body]));
''')
        self.assertEqual(out, [None, "Keep this", "Later"])

    def test_replaced_device_link_disappears(self):
        out = self.run_js(("devices.js", "lang.js", "ui.js"),
                          {"targets.js": "export const targets=[],providers=[];"}, r'''
import {setup} from "./dom.js";
const env=setup({signIn:"device"});
let issued=1;
env.setFetch(async(url,opts)=>env.json(opts?.body?
  {issued,code:"ABCD",link:"https://hub.example.com/login#ABCD",minutes:10}:
  {devices:[],waiting:true,issued}));
const {devicesRow}=await import("./devices.js");
const [box]=devicesRow();document.body.append(box);await env.flush();
await box.querySelector("[data-do=add]").onclick();
const shown=[];
for(issued of [1,2]){
  env.runTimers(t=>t.ms===3000);await env.flush();
  shown.push(!!box.querySelector(".dv-new strong"));
}
console.log(JSON.stringify(shown));
''')
        self.assertEqual(out, [True, False])

    def cloud(self, script):
        return self.run_js(("cloud.js", "lang.js", "ui.js"), {"targets.js":"export const targets=[];"}, r'''
import {setup} from "./dom.js";
const env=setup(), calls=[], gate=env.defer();
document.documentElement.dataset.cloud="1";
document.getElementById=()=>document.body;
const {backupPart,cameBack}=await import("./cloud.js");
let box,panel;
// Whoever leaves the part and comes back gets a new one.
const toggle=async open=>{
  if(open){[box]=backupPart();document.body.replaceChildren(box);panel=box.querySelector("div");}else box.remove();
  await env.flush();
};
env.setFetch(async(url,opts)=>{
  const {action,file}=JSON.parse(opts.body);
  calls.push(file??action);
  if(action==="return")throw Error("offline");
  return env.json(action==="app"?{fault:"file"}:{connected:calls.includes("return")});
});
''' + script)

    def test_cloud_file_can_be_chosen_again_after_error(self):
        self.assertEqual(self.cloud('''
await toggle(true);
const target=panel.querySelector("input[name=app]");
target.files=[{size:3,text:async()=>"bad"}];
for(let n=0;n<2;n++){
  if(target.value==="bad.json")break;
  target.value="bad.json";await panel.onchange({target});await env.flush();
}
console.log(JSON.stringify([calls,target.value]));
'''), [["status", "bad", "bad"], ""])

    def test_cloud_close_during_file_read(self):
        self.assertEqual(self.cloud('''
await toggle(true);
const target=panel.querySelector("input[name=app]");
target.files=[{size:3,text:()=>gate.promise}];
const read=panel.onchange({target});
await toggle(false);await toggle(true);
gate.resolve("old");await read;await env.flush();
console.log(JSON.stringify(calls));
'''), ["status", "status"])

    def test_lost_cloud_return_only_reads_status(self):
        self.assertEqual(self.cloud('''
cameBack({state:"one",code:"once"});
await toggle(true);
env.runTimers(t=>t.ms===2000);await env.flush();
console.log(JSON.stringify([calls,!!panel.querySelector('[data-cloud-action="pause"]')]));
'''), [["return", "status"], True])

    def test_cloud_return_and_first_status_lost(self):
        self.assertEqual(self.cloud('''
cameBack({state:"one",code:"once"});
env.setFetch(async(url,opts)=>{
  calls.push(JSON.parse(opts.body).action);
  if(calls.length<=2)throw Error("offline");
  return env.json({connected:true});
});
await toggle(true);
for(let i=0;i<2;i++){env.runTimers(t=>t.ms===2000);await env.flush();}
console.log(JSON.stringify([calls,!!panel.querySelector('[data-cloud-action="pause"]')]));
'''), [["return", "status", "status"], True])

    def test_cloud_another_tab_showed_the_key(self):
        self.assertEqual(self.cloud('''
let asked=0;
window.confirm=()=>{asked++;return false;};
env.setFetch(async(url,opts)=>{
  const {action}=JSON.parse(opts.body);
  calls.push(action);
  return env.json(action==="show"?{fault:"key"}:{shown:calls.length>1});
});
await toggle(true);
for(let i=0;i<2;i++){
  await panel.onclick({target:panel.querySelector('[data-cloud-action="show"]')});
  await env.flush();env.runTimers(t=>t.ms===0);await env.flush();
}
console.log(JSON.stringify([calls,asked]));
'''), [["status", "show", "status"], 1])

    def test_cloud_new_file_wins_slow_read(self):
        self.assertEqual(self.cloud('''
await toggle(true);
const target=panel.querySelector("input[name=app]");
target.files=[{size:3,text:()=>gate.promise}];
const read=panel.onchange({target});
target.files=[{size:3,text:async()=>"new"}];
await panel.onchange({target});await env.flush();
gate.resolve("old");await read;await env.flush();
console.log(JSON.stringify(calls));
'''), ["status", "new"])

    def test_cloud_google_wait_does_not_hide_key(self):
        self.assertEqual(self.cloud('''
location.assign=()=>{};
env.setFetch(async(url,opts)=>{
  const {action}=JSON.parse(opts.body);
  calls.push(action);
  return env.json(action==="connect"?{go:"https://accounts.google.com/"}:
    action==="show"?{key:"example"}:{client:true,web:true});
});
await toggle(true);
for(const op of ["connect","show"]){
  await panel.onclick({target:panel.querySelector('[data-cloud-action="'+op+'"]')});await env.flush();
}
env.runTimers(t=>t.ms===2000);await env.flush();
console.log(JSON.stringify([calls,panel.querySelector("code")?.textContent]));
'''), [["status", "connect", "show"], "example"])

    def test_cloud_reopen_follows_sign_in_in_another_window(self):
        self.assertEqual(self.cloud('''
env.setFetch(async(url,opts)=>{
  calls.push(JSON.parse(opts.body).action);
  return env.json(calls.length<3?{client:true,web:true,away:true}:{connected:true});
});
await toggle(true);await toggle(false);await toggle(true);
const retry=!!panel.querySelector('[data-cloud-action="connect"]');
env.runTimers(t=>t.ms===2000);await env.flush();
console.log(JSON.stringify([calls,retry,!!panel.querySelector('[data-cloud-action="pause"]')]));
'''), [["status"]*3, True, True])

    def test_cloud_old_return_keeps_expiry_message_during_another_sign_in(self):
        self.assertEqual(self.cloud('''
cameBack({state:"old",code:"once"});
env.setFetch(async(url,opts)=>{
  calls.push(JSON.parse(opts.body).action);
  return env.json(calls.length===1?{fault:"expired"}:{client:true,web:true,away:true});
});
await toggle(true);
env.runTimers(t=>t.ms===0);await env.flush();
const note=box.querySelector("[role=status]"),first=note.textContent;
env.runTimers(t=>t.ms===2000);await env.flush();
console.log(JSON.stringify([!!first,first===note.textContent,calls.filter(a=>a==="return").length]));
'''), [True, True, 1])

    def test_account_start_after_sign_in(self):
        out = self.run_js(("accounts.js", "lang.js", "ui.js"), {}, r'''
import {setup} from "./dom.js";
const env=setup();
let login="out";
env.setFetch(async()=>env.json({alone:login==="out",start:["start chat"],
  providers:[{role:"controller",installed:true,phase:login,login,portal:["Site","https://example.com"]}]}));
const {accountsPage}=await import("./accounts.js");
const root=await accountsPage();
await env.flush();
const shown=()=>!root.querySelector(".starts").closest("[hidden]")&&!!root.querySelector(".starts code");
const before=shown(),install=root.querySelector(".welcome li").hidden;
login="ready";
await root.querySelector(".verify").onclick();
const existing=await accountsPage();await env.flush();
await existing.querySelector(".verify").onclick();
console.log(JSON.stringify([before,shown(),root.querySelector(".welcome").hidden,install,
  !!existing.querySelector(".starts").closest("[hidden]")]));
''')
        self.assertEqual(out, [False, True, True, True, True])

    def cloud_setup(self, script):
        return self.run_js(("cloud.js", "lang.js", "ui.js"), {"targets.js":"export const targets=[];"}, r'''
import {setup} from "./dom.js";
const env=setup(), calls=[];
document.documentElement.dataset.cloud="1";
document.getElementById=()=>document.body;
env.setFetch(async(url,opts)=>{
  calls.push(JSON.parse(opts.body).action);
  return env.json({client:true,web:true,back:"https://hub.example.com/ultra"});
});
const {backupPart}=await import("./cloud.js");
let box,panel;
const open=async()=>{[box]=backupPart();document.body.replaceChildren(box);panel=box.querySelector("div");await env.flush();};
await open();
''' + script)

    def test_cloud_key_done(self):
        out = self.cloud_setup(r'''
env.setFetch(async()=>env.json({confirmed:true,shown:true}));
await open();
console.log(JSON.stringify(panel.querySelector("li").textContent));
''')
        self.assertIn("confirmed", out.lower())

    def test_cloud_partial_client(self):
        out = self.cloud_setup(r'''
panel.querySelector('input[name="client_secret"]').value="sample";
await panel.onclick({target:panel.querySelector('[data-cloud-action="typed"]')});
await env.flush();
console.log(JSON.stringify([calls,!!box.querySelector("[role=status]").textContent]));
''')
        self.assertEqual(out, [["status"], True])

    def test_cloud_closed_file(self):
        out = self.cloud_setup(r'''
const gate=env.defer(),target=panel.querySelector('input[name="app"]');
target.files=[{size:10,text:()=>gate.promise}];
const read=panel.onchange({target});
await open();
gate.resolve("{}");await read;await env.flush();
console.log(JSON.stringify(calls));
''')
        self.assertEqual(out, ["status", "status"])

    def test_cloud_wait_survives_a_lost_page_poll(self):
        out = self.run_js(("cloud.js", "lang.js", "ui.js"), {"targets.js":"export const targets=[];"}, r'''
import {setup} from "./dom.js";
const env=setup(), calls=[];
document.documentElement.dataset.cloud="1";
document.getElementById=()=>document.body;
env.setFetch(async(url,opts)=>{
  calls.push(JSON.parse(opts.body).action);
  if(calls.length===2)throw Error("offline");
  return env.json(calls.length===1?{code:"AB",id:"one"}:{connected:true});
});
const {backupPart}=await import("./cloud.js");
const [box]=backupPart();document.body.append(box);await env.flush();
for(let i=0;i<2;i++){env.runTimers(t=>t.ms===2000);await env.flush();}
const connected=!!box.querySelector('[data-cloud-action="pause"]')&&!box.querySelector("strong");
env.setFetch(async(url,opts)=>env.json({code:"CD",id:"two"},JSON.parse(opts.body).action==="poll"?403:200));
document.body.replaceChildren(...backupPart());await env.flush();
env.runTimers(t=>t.ms===2000);await env.flush();
console.log(JSON.stringify([calls,connected,env.pendingTimers(t=>t.ms===2000).length]));
''')
        self.assertEqual(out, [["status", "poll", "status"], True, 0])

    def test_everywhere_warns_before_replacing_chat_pictures(self):
        source = (STATIC/"backgrounds.js").read_text()
        header = source[source.index('root.innerHTML=`<div class="art-scope"'):source.index('<div class="row art-actions"')]
        out = self.run_js(("lang.js",), {}, r'''
import {setup} from "./dom.js";
setup();
const {tr}=await import("./lang.js"),root=document.createElement("section"),at="chat/one",name="One",esc=s=>s;
''' + header + r'''`;
console.log(JSON.stringify(root.textContent));
''')
        self.assertIn("replaces", out)
        self.assertIn("chat", out.lower())
        self.assertIn("undo", out.lower())

    def test_send_keys_ignore_composition_and_guard_a_pending_form(self):
        source = (STATIC/"ultra.js").read_text()
        keys = source[source.index("const sendKeys="):source.index("const askedAt=")]
        guard = source[source.index("function guarded("):source.index("async function post(")]
        out = self.run_js((), {}, r'''
import {setup} from "./dom.js";
const env=setup(),gate=env.defer(),form={inert:false,contains:()=>false};
let submits=0,prevented=0,key,failed;
const report=e=>failed=e.message;
''' + keys + guard + r'''
const press=guarded(async()=>{submits++;await gate.promise;throw Error("offline");});
form.requestSubmit=()=>press({currentTarget:form});
sendKeys({form,addEventListener:(type,fn)=>{if(type==="keydown")key=fn;}});
const hit=opts=>key({key:"Enter",preventDefault(){prevented++;},...opts});
hit({});hit({ctrlKey:true,isComposing:true});hit({metaKey:true,key:"Tab"});
if(prevented)throw Error("unexpected submit");
hit({ctrlKey:true});hit({metaKey:true});
const pending=form.inert;
gate.resolve();await env.flush();
console.log(JSON.stringify([submits,prevented,pending,form.inert,failed]));
''')
        self.assertEqual(out, [1, 2, True, False, "offline"])

    def test_replaced_chat_waits_for_typing_and_saved_drafts(self):
        source = (STATIC/"ultra.js").read_text()
        code = source[source.index("const replaced=new Set(),RENEWED="):source.index("function prepare(s)")]
        out = self.run_js((), {}, r'''
let now=100000,wrote=now,touched=now,current="chat/map",reloads=0,clear=true,saved=true,again,replace;
Date.now=()=>now;
const HUB="test",READING=/^brief/,nothingLost=()=>clear,kept=()=>saved;
const location={reload(){reloads++;}},sessionStorage={getItem:k=>sessionStorage[k],setItem:(k,v)=>sessionStorage[k]=v};
const document={hidden:false,addEventListener:(type,fn)=>{if(type==="replaced")replace=fn;}};
const setInterval=fn=>{again=fn;return 1;};
''' + code + r'''
replace({detail:"map"});
const check=()=>{again();return reloads;};
now+=19999;const result=[check()];
now++;saved=false;result.push(check());saved=true;clear=false;result.push(check());
clear=true;document.hidden=true;result.push(check());document.hidden=false;
touched=now;result.push(check());now+=1500;result.push(check(),check());
now+=60000;current="chat/other";touched=now-44999;result.push(check());now++;result.push(check());
console.log(JSON.stringify(result));
''')
        self.assertEqual(out, [0, 0, 0, 0, 0, 1, 1, 1, 2])

    def test_task_receipt_survives_a_lost_reply_and_parallel_click(self):
        source = (STATIC/"ultra.js").read_text()
        code = source[source.index("const requests=new Map()"):source.index("const statusText=")]
        out = self.run_js((), {}, r'''
let seq=0,state="idle",lost=true;
const uid=()=>String(++seq),tr=s=>s[0],calls=[];
async function post(space,fields,route){
  if(route==="status")return {state,ticket:space};
  calls.push([space,fields.action,fields.request,fields.ticket]);
  if(lost&&fields.action!=="lookup")throw Error("lost");
  return {delivery:"sent",request:fields.request};
}
''' + code + r'''
const send=s=>submit(s,{action:"message",message:"Check"});
const pair=await Promise.all([send("a"),send("a")]);
lost=false;
await send("b");
state="active";
const busy=await send("c").catch(err=>err.busy);
console.log(JSON.stringify([pair.map(x=>x.request),busy,calls]));
''')
        self.assertEqual(out, [["1", "1"], True, [["a", "message", "1", "a"],
                         ["a", "lookup", "1", None], ["a", "lookup", "1", None], ["b", "message", "2", "b"]]])

    def test_live_question_keeps_draft_but_waits_for_a_click(self):
        self.assertEqual(test_pages.PageBehaviourTests.decisions(self, '''
const questions=[{title:"Next?",options:[{label:"Wait"},{label:"Review"}],free:true}];
d.update({questionDrafts:questions});
document.querySelector("select").value="1";
document.querySelector("input").value="Keep my note";
add("new",{kind:"input",questions});
console.log(JSON.stringify([document.querySelectorAll("select").map(s=>s.value),
  document.querySelector("input").value,posts]));
'''), [["1"], "Keep my note", []])

    def test_slow_stop_unlocks_without_sending_again(self):
        out = self.run_js(("stop.js", "lang.js"), {}, r'''
import {setup} from "./dom.js";
const env=setup(),gate=env.defer(),button={},sent=[];
const {stopButton}=await import("./stop.js");
const controls=()=>update("a",true,false);
const update=stopButton(button,{take:()=>"t",post:(_,body)=>{sent.push(body);return gate.promise;},
  check(){},controls,hint(){}});
controls();
const pending=button.onclick(),locked=button.disabled;
env.runTimers(t=>t.ms===10000);
const unlocked=!button.disabled;
gate.resolve({ok:true,json:async()=>({stopped:true})});
await pending;
console.log(JSON.stringify([locked,unlocked,sent]));
''')
        self.assertEqual(out, [True, True, [{"ticket": "t", "expectedTurn": "a"}]])

    def test_stop_names_the_target_and_delayed_note_separately(self):
        out = self.run_js(("stop.js", "lang.js"), {}, r'''
import {setup} from "./dom.js";
setup({lang:"en"});
const button={},hints=[],{stopButton}=await import("./stop.js");
const update=stopButton(button,{take:()=>"t",post:async()=>({ok:true,json:async()=>({stopped:true,turn:"m4",waitingNote:1})}),
  check(){},controls(){},hint:m=>hints.push(m)});
update("m4",true,false);
await button.onclick();
console.log(JSON.stringify(hints.at(-1)));
''')
        self.assertEqual(out, "Stop requested for message #4. Note #1 is waiting separately.")

    def test_stop_poll_before_refusal(self):
        out = self.run_js(("stop.js", "lang.js"), {}, r'''
import {setup} from "./dom.js";
const env=setup(),gate=env.defer(),button={},notes=[];
const {stopButton}=await import("./stop.js");
const update=stopButton(button,{take:()=>"t",post:()=>gate.promise,check(){},controls(){},hint:m=>notes.push(m)});
update("a",true,false);
const done=button.onclick();
update("",true,false);
gate.resolve({ok:false,json:async()=>({error:"That turn ended or changed. Nothing was stopped. Check the chat."})});
await done;
console.log(JSON.stringify(notes));
''')
        self.assertNotIn("Stopped by you.", out)
        self.assertEqual(out[-1], "That turn ended or changed. Nothing was stopped. Check the chat.")

    def test_late_stop_refusal_leaves_next_stop_pending(self):
        out = self.run_js(("stop.js", "lang.js"), {}, r'''
import {setup} from "./dom.js";
const env=setup(),first=env.defer(),second=env.defer(),button={},notes=[];
const {stopButton}=await import("./stop.js");
const update=stopButton(button,{take:()=>"t",post:(_,body)=>body.expectedTurn==="a"?first.promise:second.promise,
  check(){},controls(){update("b",true,false);},hint:m=>notes.push(m)});
update("a",true,false);
const old=button.onclick();
update("b",true,false);
const current=button.onclick();
first.resolve({ok:false,json:async()=>({error:"First ended"})});
await old;
update("b",true,false);
const pending=button.disabled;
second.resolve({ok:true,json:async()=>({stopped:true})});
await current;
update("",true,false);
console.log(JSON.stringify([pending,notes.includes("First ended"),notes.at(-1)]));
''')
        self.assertEqual(out, [True, False, "Stopped by you."])

    def test_failed_request_status(self):
        out = self.run_js(("views.js", "lang.js", "ui.js", "drafts.js", "prompts.js", "shown.js"),
                          {"targets.js": "export const targets=[],providers=[];"}, r'''
import {setup} from "./dom.js";
const env=setup();
env.setFetch(async()=>{throw Error("Offline");});
const {wireRequests}=await import("./views.js");
document.body.innerHTML='<div id="notice"></div><form id="request-form"></form><select data-request="7"><option>Open</option><option>Closed</option></select>';
const s=document.querySelector("select");
s.value="Open";
wireRequests(async()=>{});
s.value="Closed";
const saving=s.onchange();
if(!s.disabled)throw Error("can change pending status");
await saving;
console.log(JSON.stringify([s.value,s.disabled]));
''')
        self.assertEqual(out, ["Open", False])


    def test_slow_model_lists_leave_the_next_dialog_alone(self):
        source = (STATIC/"ultra.js").read_text()
        choose = source[source.index("async function chooseAgent()"):source.index("function askNew(")]
        out = self.run_js(("shift.js", "lang.js", "ui.js"), {"shown.js": "export const chineseView=false;"}, r'''
import {setup} from "./dom.js";
const env=setup(), {shiftDialog}=await import("./shift.js");
AbortSignal.timeout=()=>undefined;
const sheet=document.createElement("dialog"),panel=document.createElement("div");
sheet.append(panel);document.body.append(sheet);
const modal=(_,html)=>{panel.innerHTML=html;if(!sheet.open)sheet.showModal();};
const tr=s=>s[0],space="host",post=async()=>({private:true}),checkProviders=async()=>{},gathered=Promise.resolve();
const patience=()=>undefined,makers={},projects={},esc=s=>s,face=()=>"",say=s=>s,providerState=()=>"";
env.setFetch(async()=>env.json({signedIn:"",stops:[]}));
''' + choose + r'''
const results=[];
for(const start of [chooseAgent,()=>shiftDialog({target:"host"},{modal,sheet,panel,guarded:f=>f})]){
  const loading=start();sheet.close();modal("",'<input id="other" value="notes">');
  await loading;results.push(panel.querySelector("#other")?.value);
}
console.log(JSON.stringify(results));
''')
        self.assertEqual(out, ["notes", "notes"])

    def test_retry_uses_the_selected_question_and_translation_stays_in_its_room(self):
        source = (STATIC/"ultra.js").read_text()
        rooms = source[source.index("function askNew("):source.index("const former=")]
        out = self.run_js((), {}, r'''
import {setup} from "./dom.js";
const env=setup(), gate=env.defer(), view=document.body, temps=new Map(), copies=new Map(), posts=[];
const write=(k,v)=>v?copies.set(k,v):copies.delete(k),written=()=>[...copies];
const space="host",uid=()=>"new",go=()=>{},rail=()=>{},topic=()=>{},guarded=f=>f;
const $=s=>document.querySelector(s),esc=s=>s,empty=()=>"",face=()=>"",tr=s=>s[0],when=()=>"";
const ownWords=(s,text)=>({ready:async()=>{
  await gate.promise;text.value="Translated";text.dispatchEvent(new Event("input"));
},words:()=>text.value});
const post=async(s,b)=>{posts.push(b.op);return {};};
let current="";
''' + rooms + r'''
function room(id,closed){
  const t={id,space,model:"m",draft:"",messages:[],closed,sending:closed?{text:id}:null};
  temps.set(id,t);stayAsked(t);return t;
}
room("first",true);
const second=room("second",true);
consult(second);$("#askAgain").onclick();
const next=temps.get("new").draft, left=copies.has("consult/host/first");
const a=room("a",false);a.draft="original";current=askedAt(a);consult(a);
const sending=$("#compose").onsubmit({preventDefault(){}});
const b=room("b",false);current=askedAt(b);consult(b);
$("#draft").value="new words";$("#draft").dispatchEvent(new Event("input"));
gate.resolve();await sending;
console.log(JSON.stringify([next,left,posts,a.draft,$("#draft").value]));
''')
        self.assertEqual(out, ["second", True, [], "original", "new words"])

    def test_task_reply_and_busy_link_keep_later_edits(self):
        source = (STATIC/"ultra.js").read_text()
        start = source.index('  const text=$("#draft"),recipient=')
        compose = source[start:source.index("\n}", start)]
        out = self.run_js((), {}, r'''
import {setup} from "./dom.js";
const env=setup(), draft=new Map(), msgKey="task/a/1", t={space:"a",id:"1"},roles=[];
const $=s=>document.querySelector(s),tr=s=>s[0],sendKeys=()=>{},guarded=f=>f,load=()=>{};
let saved,reply,link,quoted,translation,posts=0;
const card=t,taskPath=()=>msgKey;
const write=(k,v)=>saved=v?.text,forget=()=>saved=null,submit=()=>{posts++;return reply.promise;};
const quote=(s,line)=>{quoted=line;return true;},toast=(m,fn)=>{link=fn;};
const ownWords=(s,text)=>({ready:async()=>{
  if(translation){
    await translation.promise;text.value="translated";text.dispatchEvent(new Event("input"));
  }
},words:()=>text.value,said:()=>""});
function open(){
  document.body.innerHTML='<form id="compose"><textarea id="draft"></textarea><select id="target"></select><button id="plus"></button><small id="context"></small></form>';
  const formDraft=draft.get(msgKey)||{text:"",action:"message",recipient:""};
  draft.set(msgKey,formDraft);
''' + compose + r'''
}
const edit=v=>{$("#draft").value=v;$("#draft").dispatchEvent(new Event("input"));};
async function send(busy){
  open();edit("first");reply=env.defer();
  const sent=$("#compose").onsubmit({preventDefault(){}});
  await env.flush();
  if(busy){
    reply.reject({busy:true});await sent;edit("second");link();
  }else{
    open();edit("second");reply.resolve({});await sent;
  }
  return [saved,$("#draft").value];
}
const cases=[await send(false),await send(true),quoted?.endsWith("first")];
open();edit("old");translation=env.defer();reply=env.defer();
const late=$("#compose").onsubmit({preventDefault(){}});
open();edit("new");
translation.resolve();reply.resolve({});await late;
cases.push([posts,saved,$("#draft").value]);
console.log(JSON.stringify(cases));
''')
        self.assertEqual(out, [["second", "second"], ["second", "second"], True, [2, "new", "new"]])

    def test_project_reply_belongs_to_the_dialog_that_asked(self):
        out = self.run_js(
            ("newproject.js", "prompts.js", "drafts.js", "ui.js", "lang.js", "shown.js"),
            {"targets.js": 'export const targets=[{id:"host",name:"Host"}],providers=[];',
             "dictation.js": "export const dictation=()=>({current:()=>false,stop(){}});"},
            r'''
import {setup} from "./dom.js";
const env=setup({lang:"en",hub:"hub"}), save=env.defer(), load=env.defer();
const info={model:"m",effort:"medium",folders:[],models:{m:"M"},efforts:["medium"],items:[]};
let slow=false;
env.setFetch(async (url,opts)=>JSON.parse(opts.body).op==="submit"?save.promise:slow?load.promise:env.json(info));
const {newProject}=await import("./newproject.js"), {read}=await import("./drafts.js");
const sheet=document.createElement("dialog"),panel=document.createElement("div");
sheet.append(panel);document.body.append(sheet);
const modal=(_,html)=>{panel.innerHTML=html;if(!sheet.open)sheet.showModal();};
const open=()=>newProject({modal,sheet,panel,toast(){},guarded:f=>f,filed(){}});
async function fill(name){
  await open();
  const form=panel.querySelector("#projectForm");
  for(const k of ["title","name","purpose"])form.elements[k].value=name;
  form.oninput();
  return form;
}
const first=await fill("one");
if(first.querySelector(".fresh").hidden||first.elements.name.required)throw Error("folder override should be optional");
const pending=first.onsubmit({preventDefault(){}});
await env.flush();sheet.close();
await fill("two");
save.resolve(env.json({online:true,items:[]}));
await pending;
window.dispatchEvent(new Event("pagehide"));
const title=read("new-project")?.title;
sheet.close();slow=true;
const loading=open();
sheet.close();modal("",'<input id="other" value="later">');
load.resolve(env.json(info));await loading;
console.log(JSON.stringify([title,panel.querySelector("#other")?.value]));
''')
        self.assertEqual(out, ["two", "later"])

    def test_request_save_keeps_next_purpose(self):
        out = self.run_js(("views.js", "lang.js", "ui.js", "drafts.js", "prompts.js", "shown.js"),
                          {"targets.js": "export const targets=[],providers=[];"}, r'''
import {setup} from "./dom.js";
const env=setup(), gate=env.defer();
env.setFetch(()=>gate.promise);
const {wireRequests}=await import("./views.js"),{read,ready}=await import("./drafts.js");
await ready;
document.body.innerHTML='<div id="notice"></div><details open><form id="request-form"><input name="purpose"><button></button></form></details>';
wireRequests(async()=>{});
const f=document.querySelector("form"),field=f.elements.purpose;
f.reset=()=>field.value="";
const edit=value=>{field.value=value;f.dispatchEvent(new Event("input"));};
edit("old");
const done=f.onsubmit(new Event("submit"));
edit("next");
gate.resolve(env.json({}));await done;
env.setFetch(async()=>{throw Error("offline");});
await f.onsubmit(new Event("submit"));
if(f.querySelector("button").disabled)throw Error("cannot retry");
console.log(JSON.stringify([field.value,read("request")?.purpose]));
''')
        self.assertEqual(out, ["next", "next"])

    def test_late_archive_does_not_reopen_the_old_question(self):
        source = (STATIC/"ultra.js").read_text()
        start = source.index('    root.querySelector("#archiveTemp")')
        action = source[start:source.index("    return root;", start)]
        out = self.run_js((), {}, r'''
import {setup} from "./dom.js";
const env=setup(),gate=env.defer(),t={id:"a",space:"host"},root=document.createElement("div");
root.innerHTML='<button id="archiveTemp"></button>';
document.body.append(root);
const release=()=>gate.promise,rail=()=>{},guarded=f=>f,askedAt=t=>"consult/"+t.space+"/"+t.id;
let current=askedAt(t),closed=false,drawn="";
const consult=t=>drawn=t.id,sheet={close:()=>closed=true};
''' + action + r'''
const done=root.querySelector("button").onclick();
root.remove();current="consult/host/b";gate.resolve();await done;
console.log(JSON.stringify([closed,drawn]));
''')
        self.assertEqual(out, [False, ""])

    def test_device_rename_leaves_the_next_name_editable(self):
        out = self.run_js(("devices.js", "lang.js", "ui.js"),
                          {"targets.js": "export const targets=[],providers=[];"}, r'''
import {setup} from "./dom.js";
const env=setup({signIn:"device"}), gate=env.defer();
const devices=[{id:1,name:"Desk"},{id:2,name:"Mobile"}];
env.setFetch(async(url,opts)=>opts?.body?gate.promise:env.json({devices}));
const {devicesRow}=await import("./devices.js");
const [box]=devicesRow();document.body.append(box);await env.flush();
const [a,b]=box.querySelectorAll(".dv-name");
a.onclick();const field=box.querySelector("li input");
field.value="Office";field.onblur();
b.onclick();const next=box.querySelectorAll("li input")[1];next.value="Tablet";
devices[0].name="Office";gate.resolve(env.json({devices}));await env.flush();
console.log(JSON.stringify([box.querySelector(".dv-name")?.textContent,next.isConnected,next.value]));
''')
        self.assertEqual(out, ["Office", True, "Tablet"])

    def test_late_settings_actions_do_not_close_the_next_dialog(self):
        source = (STATIC/"ultra.js").read_text()
        menu = source[source.index("function menu("):source.index("function coordinate(")]
        shift = (STATIC/"shift.js").read_text()
        action = shift[shift.rindex("\n", 0, shift.index('panel.querySelector(".shift-form')):shift.rindex("\n}")]
        out = self.run_js((), {}, r'''
import {setup} from "./dom.js";
setup();
const store={},esc=s=>s,tr=s=>s[0],guarded=f=>f,prefs=async()=>{},ask=async()=>({online:false}),done=()=>{},toast=()=>{};
const target="host",info={},panel=document.body,sheet={close(){this.open=false;}};
''' + menu + r'''
const states=[];
for(const key of ["pinTask","move","duty"]){
  sheet.open=true;
  panel.innerHTML='<div class="shift-form"><button class="primary" id="duty"></button></div>';
  panel.append(taskMenu({space:"a",id:"1",state:"done"}));
''' + action + r'''
  const work=panel.querySelector("#"+key).onclick();
  panel.innerHTML='<input value="later">';
  await work;states.push(sheet.open);
}
console.log(JSON.stringify(states));
''')
        self.assertEqual(out, [True, True, True])
