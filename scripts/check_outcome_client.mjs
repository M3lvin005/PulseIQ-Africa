// Offline execution of the shipped client, including lost-response retries.
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import vm from "node:vm";

class Element {
  constructor(){this.events={};this.children=[];this.value="";this.checked=true;this.disabled=false;this.hidden=false;}
  addEventListener(name,fn){this.events[name]=fn;}
  append(...items){this.children.push(...items);}
  replaceChildren(...items){this.children=items;}
  reset(){}
  focus(){}
  setAttribute(name,value){this[name]=value;}
}
const elements=new Map();
const document={getElementById(id){if(!elements.has(id))elements.set(id,new Element());return elements.get(id);},createElement(){return new Element();}};
const actor="00000000-0000-0000-0000-000000000001";
const key="00000000-0000-0000-0000-000000000002";
const org="00000000-0000-0000-0000-000000000004",workspace="00000000-0000-0000-0000-000000000005",caseId="00000000-0000-0000-0000-000000000006";
const writes=[];
let account=actor, mode="lost", committed=false, beforeUnload;
const result=()=>({observation_id:"00000000-0000-0000-0000-000000000003",request_id:key,actor_id:actor,command_sha256:"a".repeat(64),
  case_id:caseId,scope:{organization_id:org,workspace_id:workspace},action_revision:2,follow_up_run_id:key});
const history={baseline_run_id:"baseline",observations:[],actions:[{revision:2,action:"start",occurred_at:"today"}],can_record:true};
const response=(status,value)=>({status,ok:status===200,json:async()=>value});
const fetch=async(path,options={})=>{
  if(path.endsWith("/session"))return response(200,{actor_id:account,csrf_token:"fresh-token"});
  if(options.method!=="POST")return response(200,history);
  writes.push(options);
  if(mode==="lost"){committed=true;throw new Error("network lost after commit");}
  if(mode==="denied")return response(422,{error:{code:"unavailable"}});
  if(mode==="malformed")return response(200,{});
  if(mode==="wrong-case")return response(200,{...result(),case_id:key});
  return response(200,result());
};
const context=vm.createContext({document,fetch,config:{api:`/api/v1/organizations/${org}/workspaces/${workspace}/cases/${caseId}/outcomes`,actor,csrf:"initial"},
  crypto:{randomUUID:()=>key},window:{addEventListener(name,fn){if(name==="beforeunload")beforeUnload=fn;}},console});
vm.runInContext(readFileSync("src/pulseiq/assets/outcomes/review.js","utf8"),context);
const drain=async()=>{for(let n=0;n<8;n++)await new Promise(resolve=>setImmediate(resolve));};
await drain();
assert.equal(document.getElementById("fields").disabled,false);
for(const [id,value] of Object.entries({action:"2",run:key,transaction:"T-1",observed:"2026-11-03",days:"0",definition:"Comparable definition",reason:"Observed follow-up record"}))document.getElementById(id).value=value;
document.getElementById("record-form").events.submit({preventDefault(){}});
await drain();
assert.equal(committed,true);
assert.equal(document.getElementById("retry").hidden,false);
assert.equal(vm.runInContext("pending.uncertain",context),true);
const original=vm.runInContext("pending.body",context);
mode="denied";
await document.getElementById("retry").events.click();
await drain();
assert.equal(vm.runInContext("pending.body",context),original,"later rejection must not discard an earlier uncertain commit");
account="different-actor";
await document.getElementById("retry").events.click();
assert.equal(writes.length,2,"another actor cannot replay the pending observation");
account=actor;mode="malformed";
await document.getElementById("retry").events.click();
assert.equal(vm.runInContext("pending.body",context),original);
mode="wrong-case";
await document.getElementById("retry").events.click();
assert.equal(vm.runInContext("pending.body",context),original,"wrong resource response must remain uncertain");
mode="ok";
await document.getElementById("retry").events.click();
assert.equal(vm.runInContext("pending",context),null);
assert.ok(writes.every(write=>write.body===original&&write.headers["Idempotency-Key"]===key&&write.headers["X-CSRF-Token"]==="fresh-token"));
assert.equal(typeof beforeUnload,"function");
console.log("Saved outcome client recovery checks passed.");
{
  const evidence=JSON.stringify({transaction_key_sha256:"a".repeat(64),definition_version:"canonical-defaulted/1"});
  const first={observation_id:"first",captured_at:"2026-11-03T12:00:00Z",observed_on:"2026-11-03",baseline_value:1,follow_up_value:1,baseline_run_id:"baseline",follow_up_run_id:"follow-one",definition:"Same definition",action_revision:2,minimum_follow_up_days:7,evidence_json:evidence};
  const second={...first,observation_id:"second",captured_at:"2026-11-10T12:00:00Z",observed_on:"2026-11-10",follow_up_value:0,follow_up_run_id:"follow-two"};
  context.chartFixture={observations:[first,second],cohorts:[{cohort_id:"cohort",observed_on:"2026-11-03",action_revision:2,follow_up_run_id:"follow-one",matched_records:2,observations:3,transitions:{"0→0":0,"0→1":0,"1→0":1,"1→1":1}}]};
  vm.runInContext("renderComparisons(chartFixture)",context);
  assert.equal(document.getElementById("transition-values").children.length,4);
  assert.match(document.getElementById("cohort-summary").textContent,/2 distinct matched records · 3 saved captures/);
  document.getElementById("capture-a").value="first";document.getElementById("capture-b").value="second";
  vm.runInContext("compareCaptures()",context);
  assert.match(document.getElementById("comparison").textContent,/flag difference: -1/);
  assert.match(document.getElementById("comparison").textContent,/follow-one/);
  assert.match(document.getElementById("comparison").textContent,/follow-two/);
  second.evidence_json=JSON.stringify({transaction_key_sha256:"b".repeat(64),definition_version:"canonical-defaulted/1"});
  vm.runInContext("compareCaptures()",context);
  assert.match(document.getElementById("comparison").textContent,/Unavailable/);
}
console.log("Saved outcome charts and matched-capture comparisons passed.");
