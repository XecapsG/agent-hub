"""Slow replies after leaving a form or opening a different one."""
import shutil
import unittest

import test_pages
from hub.server import STATIC


@unittest.skipUnless(shutil.which("node"), "needs node")
class PendingForms(unittest.TestCase):
    run_js = test_pages.PageBehaviourTests.run_js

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

    def test_stop_poll_before_refusal(self):
        out = self.run_js(("stop.js", "lang.js"), {}, r'''
import {setup} from "./dom.js";
const env=setup(),gate=env.defer(),button={},notes=[];
const {stopButton}=await import("./stop.js");
const update=stopButton(button,{take:()=>"t",post:()=>gate.promise,check(){},controls(){},hint:m=>notes.push(m)});
update("a",true,false);
const done=button.onclick();
update("",true,false);
gate.resolve({ok:false,json:async()=>({error:"Already finished"})});
await done;
console.log(JSON.stringify(notes));
''')
        self.assertNotIn("Stopped by you.", out)
        self.assertEqual(out[-1], "Already finished")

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
const first=await fill("one"), pending=first.onsubmit({preventDefault(){}});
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
const store={},esc=s=>s,tr=s=>s[0],guarded=f=>f,prefs=async()=>{},ask=async()=>{},done=()=>{},toast=()=>{};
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
