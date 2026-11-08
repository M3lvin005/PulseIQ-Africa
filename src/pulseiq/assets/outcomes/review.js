"use strict";
const el=id=>document.getElementById(id);
let pending=null,inFlight=false;
const status=message=>{el("status").textContent=message;};
el("case-link").href=config.api.replace(/\/outcomes$/, "/review");
function safeResult(value){
  const uuid=/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
  const source=config.api.split("/"),command=JSON.parse(pending.body);
  return value&&typeof value.observation_id==="string"&&uuid.test(value.observation_id)&&
    value.request_id===pending.key&&value.actor_id===pending.actor&&value.case_id===source[8]&&
    value.scope?.organization_id===source[4]&&value.scope?.workspace_id===source[6]&&
    value.action_revision===command.action_revision&&value.follow_up_run_id===command.follow_up_run_id&&
    typeof value.command_sha256==="string"&&/^[0-9a-f]{64}$/.test(value.command_sha256);
}
async function get(path){const response=await fetch(path,{credentials:"same-origin",cache:"no-store"});if(!response.ok)throw new Error("Access or saved source unavailable. Sign in again if needed, then refresh.");return response.json();}
async function refresh(){try{const data=await get(config.api);el("baseline").textContent="Original validation run: "+data.baseline_run_id;el("history").replaceChildren();for(const item of data.observations){const row=document.createElement("tr");for(const value of [item.captured_at,item.action_revision,item.observed_on,item.baseline_value,item.follow_up_value]){const cell=document.createElement("td");cell.textContent=String(value);row.append(cell);}const cell=document.createElement("td"),details=document.createElement("details"),summary=document.createElement("summary"),evidence=document.createElement("pre");summary.textContent=item.definition; evidence.textContent=item.evidence_json;details.append(summary,evidence);cell.append(details);row.append(cell);el("history").append(row);}el("action").replaceChildren();for(const action of data.actions){const option=document.createElement("option");option.value=String(action.revision);option.textContent=`Action ${action.revision}: ${action.action} · ${action.occurred_at}`;el("action").append(option);}el("fields").disabled=!!pending||!data.can_record||!data.actions.length;if(!pending)status(data.can_record?(data.observations.length?"History loaded.":"No outcome observations recorded yet."):"Read-only history. Recording requires analytical access and a recorded investigation action.");}catch(error){if(!pending)status(error.message);}}
async function send(){
  if(!pending||inFlight)return;
  inFlight=true;
  el("retry").hidden=true;el("fields").disabled=true;
  try{
    const session=await get(config.api+"/session");
    if(session.actor_id!==pending.actor)throw new Error("Sign in as the original author before retrying this observation.");
    if(typeof session.csrf_token!=="string")throw new Error("Refresh authenticated access before retrying.");
    const previouslyUncertain=pending.uncertain;
    pending.uncertain=true;
    const response=await fetch(config.api,{method:"POST",credentials:"same-origin",headers:{"Content-Type":"application/json","X-CSRF-Token":session.csrf_token,"Idempotency-Key":pending.key},body:pending.body});
    let data;
    try{data=await response.json();}catch{throw new Error("The response is uncertain. Retry the original observation.");}
    if(!response.ok){
      if(previouslyUncertain||response.status>=500||response.status===408)throw new Error("The result is uncertain. Keep this page open and retry the original observation.");
      if(response.status===401||response.status===403)throw new Error("Sign in again as the original author, then retry.");
      pending=null;throw new Error("Comparison unavailable. Check the selected source, unique record, canonical target and follow-up window.");
    }
    if(!safeResult(data))throw new Error("The response is uncertain. Retry the original observation.");
    pending=null;el("record-form").reset();status("Observation recorded. This comparison does not establish causal impact.");await refresh();
  }catch(error){
    if(pending){el("retry").hidden=false;status(error.message);el("retry").focus();}else{await refresh();status(error.message);}
  }finally{inFlight=false;}
}
el("record-form").addEventListener("submit",event=>{event.preventDefault();if(pending)return;pending={actor:config.actor,key:crypto.randomUUID(),uncertain:false,body:JSON.stringify({action_revision:Number(el("action").value),follow_up_run_id:el("run").value,transaction_id:el("transaction").value,observed_on:el("observed").value,minimum_follow_up_days:Number(el("days").value),definition:el("definition").value,reason:el("reason").value,comparability_confirmed:el("confirm").checked})};send();});
el("retry").addEventListener("click",send);el("refresh").addEventListener("click",refresh);window.addEventListener("beforeunload",event=>{if(pending){event.preventDefault();event.returnValue="";}});refresh();
