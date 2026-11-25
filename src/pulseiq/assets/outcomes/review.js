"use strict";
const el=id=>document.getElementById(id);
let pending=null,inFlight=false;
let savedHistory={observations:[],cohorts:[]};
function renderCohort(){
  const cohort=(savedHistory.cohorts||[]).find(item=>item.cohort_id===el("cohort").value);
  el("transition-chart").replaceChildren();el("transition-values").replaceChildren();
  if(!cohort){el("cohort-summary").textContent="No comparable observations recorded yet.";el("cohort-evidence").textContent="";return;}
  el("cohort-summary").textContent=`${cohort.matched_records} distinct matched records · ${cohort.observations} saved captures · observed ${cohort.observed_on}.`;
  const maximum=Math.max(1,...Object.values(cohort.transitions));
  for(const [transition,count] of Object.entries(cohort.transitions)){
    const row=document.createElement("div"),label=document.createElement("span"),bar=document.createElement("meter"),number=document.createElement("span");
    label.textContent=transition;bar.min=0;bar.max=maximum;bar.value=count;bar.setAttribute("aria-label",transition+": "+count+" records");number.textContent=String(count);row.append(label,bar,number);el("transition-chart").append(row);
    const tr=document.createElement("tr"),name=document.createElement("th"),value=document.createElement("td");name.scope="row";name.textContent=transition;value.textContent=String(count);tr.append(name,value);el("transition-values").append(tr);
  }
  el("cohort-evidence").textContent=JSON.stringify(cohort,null,2);
}
function renderComparisons(data){
  savedHistory=data;const old=el("cohort").value;el("cohort").replaceChildren();
  for(const cohort of data.cohorts||[]){const option=document.createElement("option");option.value=cohort.cohort_id;option.textContent=`${cohort.observed_on} · action ${cohort.action_revision} · run …${cohort.follow_up_run_id.slice(-8)} · ${cohort.matched_records} records`;el("cohort").append(option);}
  if((data.cohorts||[]).some(item=>item.cohort_id===old))el("cohort").value=old;else if((data.cohorts||[]).length)el("cohort").value=data.cohorts[0].cohort_id;
  for(const id of ["capture-a","capture-b"]){el(id).replaceChildren();for(const item of data.observations){const option=document.createElement("option");option.value=item.observation_id;option.textContent=`${item.captured_at} · observed ${item.observed_on} · ${item.baseline_value}→${item.follow_up_value} · …${item.observation_id.slice(-8)}`;el(id).append(option);}}
  el("compare").disabled=data.observations.length<2;el("comparison").textContent="";renderCohort();
}
function compareCaptures(){
  const a=savedHistory.observations.find(item=>item.observation_id===el("capture-a").value),b=savedHistory.observations.find(item=>item.observation_id===el("capture-b").value);
  if(!a||!b||a.observation_id===b.observation_id){el("comparison").textContent="Choose two different saved captures.";return;}
  let first,second;try{first=JSON.parse(a.evidence_json);second=JSON.parse(b.evidence_json);}catch{el("comparison").textContent="Saved comparison evidence is unavailable.";return;}
  if(!first.transaction_key_sha256||first.transaction_key_sha256!==second.transaction_key_sha256||a.baseline_run_id!==b.baseline_run_id||a.definition!==b.definition||first.definition_version!==second.definition_version){el("comparison").textContent="Unavailable: these captures do not share a matched record, baseline and outcome definition.";return;}
  el("comparison").textContent=`First: ${a.baseline_value}→${a.follow_up_value} on ${a.observed_on}, run ${a.follow_up_run_id}, action ${a.action_revision}, minimum ${a.minimum_follow_up_days} days. Second: ${b.baseline_value}→${b.follow_up_value} on ${b.observed_on}, run ${b.follow_up_run_id}, action ${b.action_revision}, minimum ${b.minimum_follow_up_days} days. Observed follow-up flag difference: ${b.follow_up_value-a.follow_up_value}. Dates are reviewer attestations; this does not establish causal impact.`;
}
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
async function refresh(){try{const data=await get(config.api);renderComparisons(data);el("baseline").textContent="Original validation run: "+data.baseline_run_id;el("history").replaceChildren();for(const item of data.observations){const row=document.createElement("tr");for(const value of [item.captured_at,item.action_revision,item.observed_on,item.baseline_value,item.follow_up_value]){const cell=document.createElement("td");cell.textContent=String(value);row.append(cell);}const cell=document.createElement("td"),details=document.createElement("details"),summary=document.createElement("summary"),evidence=document.createElement("pre");summary.textContent=item.definition; evidence.textContent=item.evidence_json;details.append(summary,evidence);cell.append(details);row.append(cell);el("history").append(row);}el("action").replaceChildren();for(const action of data.actions){const option=document.createElement("option");option.value=String(action.revision);option.textContent=`Action ${action.revision}: ${action.action} · ${action.occurred_at}`;el("action").append(option);}el("fields").disabled=!!pending||!data.can_record||!data.actions.length;if(!pending)status(data.can_record?(data.observations.length?"History loaded.":"No outcome observations recorded yet."):"Read-only history. Recording requires analytical access and a recorded investigation action.");}catch(error){if(!pending)status(error.message);}}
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

el("cohort").addEventListener("change",renderCohort);el("compare").addEventListener("click",compareCaptures);
el("download-observations").addEventListener("click",()=>{const payload={baseline_run_id:savedHistory.baseline_run_id,cohorts:savedHistory.cohorts||[],observations:savedHistory.observations.map(item=>({observation_id:item.observation_id,action_revision:item.action_revision,observed_on:item.observed_on,captured_at:item.captured_at,baseline_run_id:item.baseline_run_id,follow_up_run_id:item.follow_up_run_id,baseline_value:item.baseline_value,follow_up_value:item.follow_up_value,definition:item.definition,minimum_follow_up_days:item.minimum_follow_up_days,evidence_sha256:item.evidence_sha256})),causal_claim:false};const url=URL.createObjectURL(new Blob([JSON.stringify(payload,null,2)],{type:"application/json"})),a=document.createElement("a");a.href=url;a.download="pulseiq-outcome-comparison.json";a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);});
