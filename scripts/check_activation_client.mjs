// Offline runtime checks: real client script, no browser or network access.
import assert from "node:assert/strict";
import {readFile} from "node:fs/promises";
import vm from "node:vm";
const script=await readFile(new URL("../src/pulseiq/assets/activation/review.js",import.meta.url),"utf8");
class Element{
 constructor(){this.children=[];this.handlers=new Map();this.hidden=false;this.disabled=false;this.checked=false;this.value="";this.textContent="";}
 append(...items){this.children.push(...items);} replaceChildren(...items){this.children=[...items];}
 addEventListener(name,handler){this.handlers.set(name,handler);} focus(){}
 querySelectorAll(){const result=[];function walk(item){if(item.type==="checkbox"&&item.checked)result.push(item);for(const child of item.children)walk(child);}walk(this);return result;}
}
const elements=new Map(),get=id=>{if(!elements.has(id))elements.set(id,new Element());return elements.get(id);};
let account="actor",sessionStatus=200,first=true,commits=0,malformed=false;
const writes=[],body={validation_run_id:"run",dataset_version_id:"version",mapping_version_id:"mapping",artifact_sha256:"a".repeat(64),
 schema_fingerprint:"b".repeat(64),capabilities:["transaction_analytics"],expected_revision:0,reason:"Reviewed version evidence."};
const snapshot={source:{current_status:"ready",run:{...body,completed_at:"2026-11-05T00:00:00Z",validation_policy_version:"validation/1",
 assessment:{rows:10,columns:2,composite_score:90,issues:[{severity:"warn",message:"Finding <script>text only</script>",recovery:"Review original records."}]}}},
 current:null,expected_revision:0,selection:{eligible:true,capabilities:["transaction_analytics"],policy_version:"activation/1",rejection_codes:[],
 blocking_issue_ordinals:[],warning_issue_ordinals:[1],acknowledged_warning_ordinals:[]},
 capability_options:[{eligible:true,capabilities:["transaction_analytics"],rejection_codes:[],blocking_issue_ordinals:[]},
 {eligible:false,capabilities:["model_exploration"],rejection_codes:["capability_not_ready:model_exploration"],blocking_issue_ordinals:[2]}]};
const context=vm.createContext({cfg:{base:"https://example.invalid/activation",run:"run",actorId:"actor"},
 document:{getElementById:get,createElement:()=>new Element()},window:{addEventListener(){}},AbortSignal,
 fetch:async(url,options={})=>{
  if(url.endsWith("/session"))return {ok:sessionStatus===200,status:sessionStatus,json:async()=>({actor_id:account,csrf:"fresh-csrf"})};
  if(options.method==="POST"){
   writes.push({body:options.body,key:options.headers["Idempotency-Key"],csrf:options.headers["X-CSRF-Token"]});
   if(first){first=false;commits++;throw new Error("Lost response after commit");}
   return {ok:true,status:200,json:async()=>({replayed:true,decision:{request_id:malformed?"wrong":"original-key",actor_id:"actor",
    validation_run_id:"run",dataset_version_id:"version",revision:1}})};
  }
  return {ok:true,status:200,json:async()=>snapshot};
 }});
await vm.runInContext(script,context);
assert.equal(get("error").hidden,true);
assert.match(get("findings").children[0].textContent,/<script>text only<\/script>/);
assert.equal(get("save").disabled,false);
assert.equal(get("choices").children[1].children[0].disabled,true);
assert.equal(get("choices").children[1].children[0].checked,false);
await vm.runInContext("pending={key:'original-key',actorId:'actor',uncertain:false,body:"+JSON.stringify(JSON.stringify(body))+"};sendPending()",context);
assert.equal(vm.runInContext("pending.uncertain",context),true);
assert.equal(commits,1);assert.equal(get("pending").hidden,false);
sessionStatus=401;await vm.runInContext("sendPending()",context);
assert.equal(vm.runInContext("pending.key",context),"original-key");assert.equal(writes.length,1);
sessionStatus=200;account="different-actor";await vm.runInContext("sendPending()",context);
assert.equal(writes.length,1,"A changed account must not replay the write");
account="actor";malformed=true;await vm.runInContext("sendPending()",context);
assert.equal(vm.runInContext("pending.key",context),"original-key","Malformed success must preserve the original intent");
malformed=false;await vm.runInContext("sendPending()",context);
assert.equal(vm.runInContext("pending",context),null);assert.equal(get("pending").hidden,true);
assert.equal(commits,1);assert.equal(writes.length,3);
assert.ok(writes.every(item=>item.key==="original-key"&&item.body===JSON.stringify(body)&&item.csrf==="fresh-csrf"));
assert.match(get("status").textContent,/Original activation confirmed at revision 1/);
const blocked=structuredClone(snapshot);
blocked.selection.eligible=false;blocked.selection.rejection_codes=["capability_not_ready:transaction_analytics"];
blocked.capability_options=[{eligible:false,capabilities:["transaction_analytics"],rejection_codes:blocked.selection.rejection_codes,blocking_issue_ordinals:[]},
 {eligible:true,capabilities:["customer_analytics"],rejection_codes:[],blocking_issue_ordinals:[]}];
vm.runInContext("render("+JSON.stringify(blocked)+",['transaction_analytics']);lock(false)",context);
assert.equal(vm.runInContext("JSON.stringify(selected())",context),"[]","An unavailable default must not remain checked and trap the selection");
assert.equal(get("save").disabled,true);
get("choices").children[1].children[0].checked=true;
assert.equal(vm.runInContext("JSON.stringify(selected())",context),'["customer_analytics"]');
sessionStatus=403;
await vm.runInContext("pending={key:'known-rejection',actorId:'actor',uncertain:false,body:"+JSON.stringify(JSON.stringify(body))+"};sendPending()",context);
assert.equal(vm.runInContext("pending",context),null,"A known pre-write denial must not create an unknown result");
assert.equal(writes.length,3);
console.log("Activation client checks passed: preview, safe text, response loss, expiry, account change, malformed success and identical retry.");
