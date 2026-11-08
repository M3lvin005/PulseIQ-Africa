"use strict";
const $=id=>document.getElementById(id),title=value=>String(value).replaceAll("_"," ");
let preview=null,pending=null,busy=false,reviewed=false;
const text=(id,value)=>{$(id).textContent=value;};
function reasonLabel(value){if(value.startsWith("capability_not_ready:"))return "Required inputs are missing or blocked.";
 return ({dataset_not_ready:"The source is not ready.",validation_not_passed:"Validation did not pass.",
 validation_not_yet_completed:"The validation completion time is not yet valid.",
 validation_policy_unsupported:"Rerun validation under the supported policy."})[value]||"Review the original findings.";}
function error(message){text("error",message);$("error").hidden=!message;}
function selected(){return [...$("choices").querySelectorAll("input:checked")].map(input=>input.value).sort();}
function lock(value){busy=value;$("choices-fields").disabled=value||!!pending;$("confirm-fields").disabled=value||!!pending;
 $("preview").disabled=value||!!pending;$("retry").disabled=value;$("save").disabled=value||!!pending||!reviewed||!preview?.selection.eligible;$("pending").hidden=!pending;}
async function api(path,options={}){let response,data;
 try{response=await fetch(cfg.base+path,{credentials:"same-origin",cache:"no-store",signal:AbortSignal.timeout(15000),...options});}
 catch{throw {message:"Connection lost. Keep this page open and retry the original request.",uncertain:true};}
 try{data=await response.json();}catch{throw {message:"The server response could not be confirmed. Retry safely.",uncertain:true};}
 if(!response.ok){const messages={400:"Review the selected analyses and reason.",401:"Your session ended. Sign in again, then retry.",
  403:"Your current access does not permit this action.",404:"This source is unavailable in the selected workspace.",
  409:"The version selection changed or the request conflicts. Review a fresh preview before making another change.",
  422:"This version cannot feed the selected analyses. Review its original findings.",429:"Too many requests. Wait before retrying."};
  throw {message:messages[response.status]||"The result could not be confirmed. Retry the original request.",
   uncertain:response.status>=500||response.status===408};}
 return data;
}
function facts(id,values){$(id).replaceChildren();for(const [name,value] of values){const dt=document.createElement("dt"),dd=document.createElement("dd");
 dt.textContent=name;dd.textContent=value;$(id).append(dt,dd);}}
function render(data,chosen){preview=data;reviewed=true;const run=data.source.run;
 facts("source",[["Records",run.assessment.rows],["Fields",run.assessment.columns],["Original quality score",run.assessment.composite_score+"%"],
  ["Validated (UTC)",new Date(run.completed_at).toISOString()],["Source status",title(data.source.current_status)]]);
 facts("lineage",[["Dataset version",run.dataset_version_id],["Mapping",run.mapping_version_id],["Validation run",run.validation_run_id],
  ["Artifact SHA-256",run.artifact_sha256],["Schema fingerprint",run.schema_fingerprint],
  ["Validation policy",run.validation_policy_version],["Activation policy",data.selection.policy_version]]);
 text("current",data.current?"Revision "+data.current.revision+" · version "+data.current.dataset_version_id+" · "+new Date(data.current.activated_at).toISOString():"No version has been selected yet.");
 $("choices").replaceChildren();for(const option of data.capability_options){const name=option.capabilities[0],label=document.createElement("label"),input=document.createElement("input"),span=document.createElement("span"),detail=document.createElement("p");
  label.className="choice";input.type="checkbox";input.value=name;input.checked=chosen.includes(name)&&option.eligible;input.disabled=!option.eligible;
  span.textContent=title(name);detail.textContent=option.eligible?"Available for this version.":"Unavailable: "+option.rejection_codes.map(reasonLabel).join(" ")+(option.blocking_issue_ordinals.length?" · findings "+option.blocking_issue_ordinals.join(", "):"");
  input.addEventListener("change",()=>{reviewed=false;text("eligibility","Selection changed. Review it before confirming.");lock(false);});label.append(input,span,detail);$("choices").append(label);}
 text("eligibility",data.selection.eligible?"Selected analyses are eligible at this evaluation.":"Selection is blocked: "+data.selection.rejection_codes.map(reasonLabel).join(" ")+(data.selection.blocking_issue_ordinals.length?" · findings "+data.selection.blocking_issue_ordinals.join(", "):""));
 text("warnings",data.selection.warning_issue_ordinals.length+" original warnings · "+data.selection.acknowledged_warning_ordinals.length+" currently acknowledged. Warnings remain part of the evidence.");
 $("findings").replaceChildren();for(const [index,issue] of run.assessment.issues.entries()){const li=document.createElement("li");li.textContent=(index+1)+" · "+title(issue.severity)+" · "+issue.message+" "+issue.recovery;$("findings").append(li);}
 $("content").hidden=false;
}
async function refresh(initial=false){if(busy||pending)return;const chosen=initial?["transaction_analytics"]:selected();
 if(!chosen.length){reviewed=false;error("Select at least one analysis before reviewing.");lock(false);return;}
 lock(true);error("");reviewed=false;text("status","Reviewing current evidence…");
 try{const data=await api("/preview?run="+encodeURIComponent(cfg.run)+chosen.map(value=>"&capability="+encodeURIComponent(value)).join(""));render(data,chosen);text("status","Preview ready. Review the findings and reason before confirming.");}
 catch(failure){error(failure.message);text("status","Preview unavailable. No change was made.");}finally{lock(false);}}
async function sendPending(){if(busy||!pending)return;lock(true);error("");text("status","Confirming version selection…");
 try{const access=await api("/session");if(access.actor_id!==pending.actorId)throw {message:"Sign in with the account that started this request before retrying.",uncertain:true};
  if(typeof access.csrf!=="string"||!access.csrf)throw {message:"Fresh request access could not be confirmed. Retry safely.",uncertain:true};
  const result=await api("",{method:"POST",headers:{"Content-Type":"application/json","X-CSRF-Token":access.csrf,"Idempotency-Key":pending.key},body:pending.body});
  const intended=JSON.parse(pending.body),decision=result.decision;
  if(!decision||decision.request_id!==pending.key||decision.actor_id!==pending.actorId||decision.validation_run_id!==intended.validation_run_id||decision.dataset_version_id!==intended.dataset_version_id||decision.revision!==intended.expected_revision+1||typeof result.replayed!=="boolean")throw {message:"The response does not confirm this request. Retry the original request.",uncertain:true};
  pending=null;reviewed=false;$("reason").value="";lock(false);await refresh();text("status","Original activation confirmed at revision "+decision.revision+". The preview shows the current selection, which may have changed later.");
 }catch(failure){error(failure.message);if(failure.uncertain)pending.uncertain=true;if(!pending.uncertain)pending=null;text("status",pending?"Result unconfirmed. Keep this page open and retry the original request.":"No new selection was confirmed. Review a fresh preview before continuing.");reviewed=false;}
 finally{lock(false);if(pending)$("retry").focus();}}
$("preview").addEventListener("click",()=>refresh());$("retry").addEventListener("click",sendPending);
$("confirm").addEventListener("submit",event=>{event.preventDefault();if(busy||pending||!reviewed||!preview?.selection.eligible)return;
 const reason=$("reason").value;if(reason!==reason.trim()||reason.length<10||reason.length>1000||/[\x00-\x1f\x7f]/.test(reason)){error("Enter a single-line reason of 10–1,000 characters.");$("reason").focus();return;}
 const run=preview.source.run;pending={key:crypto.randomUUID(),actorId:cfg.actorId,uncertain:false,body:JSON.stringify({
 validation_run_id:run.validation_run_id,dataset_version_id:run.dataset_version_id,mapping_version_id:run.mapping_version_id,
 artifact_sha256:run.artifact_sha256,schema_fingerprint:run.schema_fingerprint,capabilities:preview.selection.capabilities,
 expected_revision:preview.expected_revision,reason})};sendPending();});
window.addEventListener("beforeunload",event=>{if(pending){event.preventDefault();event.returnValue="";}});refresh(true);
