"use strict";
const cfg=JSON.parse(document.getElementById("config").textContent), $=id=>document.getElementById(id);
let selected=null,labels={},pending=null,busy=false,caseCursor=null,eventCursor=null,assigneeCursor=null;
let workQuery="";
const actionNames={note:"Add a note",assign:"Assign follow-up",start:"Start work",resolve:"Resolve investigation",reopen:"Reopen investigation"};
const title=value=>String(value||"").replaceAll("_"," ");
const messages={
  case_revision_conflict:"Someone else updated this investigation. Refresh, review the changes, and submit a new action.",
  case_request_conflict:"This request key belongs to a different action. Refresh and review the recorded history.",
  independent_case_review_required:"An independent reviewer must resolve this investigation.",
  case_owner_ineligible:"The assignee's access has changed. Refresh the team list and select an eligible member.",
  case_access_denied:"Your current workspace access does not allow this operation.",
  invalid_case_reason:"Use a reason of 10–1,000 characters on one line.",
  restricted_case_reason:"Remove personal and account details from the reason.",
  case_not_found:"This investigation is unavailable in your current workspace.",
  case_issue_not_found:"This original finding is unavailable. Return to quality review and select it again."
};
function text(id,value){$(id).textContent=value;}
function error(message){text("error",message||"");$("error").hidden=!message;}
function lock(value){busy=value;$("refresh").disabled=value||!!pending;$("create-fields").disabled=value||!!pending;$("action-fields").disabled=value||!!pending;$("filter-fields").disabled=value||!!pending;$("retry").disabled=value;$("more-cases").disabled=value||!!pending;$("more-events").disabled=value||!!pending;$("uncertain").hidden=!pending||value;}
function pair(parent,label,value){const dt=document.createElement("dt"),dd=document.createElement("dd");dt.textContent=label;dd.textContent=value;parent.append(dt,dd);}
function name(actor){return labels[actor]||"Former or unavailable member";}
async function api(path,options={}){
  const controller=new AbortController(),timer=setTimeout(()=>controller.abort(),15000);
  try{
    const response=await fetch(cfg.base+path,{...options,credentials:"same-origin",mode:"same-origin",redirect:"error",signal:controller.signal,
      headers:{Accept:"application/json",...(options.headers||{})}});
    let data;try{data=await response.json();}catch{throw {message:"The server response could not be confirmed.",uncertain:true};}
    if(!response.ok){const code=data.error&&data.error.code;throw {status:response.status,message:messages[code]||({401:"Your session expired. Sign in again.",403:"This request is not permitted.",404:"The requested evidence is unavailable.",429:"Too many requests. Wait before trying again."}[response.status])||"The request could not be completed.",uncertain:response.status>=500||response.status===408};}
    return data;
  }catch(failure){if(failure.message&&failure.status)throw failure;throw {message:failure.message||"The result could not be confirmed. Retry the same request.",uncertain:true};}
  finally{clearTimeout(timer);}
}
async function listCases(reset){
  const page=await api("?limit=25"+workQuery+(!reset&&caseCursor?"&cursor="+encodeURIComponent(caseCursor):""));
  if(reset)$("cases").replaceChildren();caseCursor=page.next_cursor;
  for(const item of page.items){const li=document.createElement("li"),heading=document.createElement("h3"),link=document.createElement("a"),summary=document.createElement("p");
    link.href=cfg.base+"/"+encodeURIComponent(item.case_id)+"/review";link.textContent=item.finding||"Validation finding";heading.append(link);
    summary.textContent=title(item.status)+" · "+item.owner_label+" · "+new Date(item.created_at).toLocaleString()+(item.due_date?" · Due "+item.due_date:"");li.append(heading,summary);$("cases").append(li);}
  $("empty").hidden=$("cases").children.length>0;$("more-cases").hidden=!caseCursor;
  if(!$("empty").hidden)$("empty").textContent=workQuery?"No saved investigations match these filters. Clear filters to see all work.":"No investigations have been saved in this workspace. Start one from a finding in quality review.";
}
async function loadAssignees(reset){
  const page=await api("/assignees?limit=25"+(!reset&&assigneeCursor?"&cursor="+encodeURIComponent(assigneeCursor):""));
  if(reset){$("assignee").replaceChildren();const prompt=document.createElement("option");prompt.value="";prompt.textContent="Choose a team member";$("assignee").append(prompt);}
  assigneeCursor=page.next_cursor;
  for(const member of page.items){if([...$("assignee").options].some(option=>option.value===member.actor_id))continue;const option=document.createElement("option");option.value=member.actor_id;option.textContent=member.label+" · "+title(member.role)+" · …"+member.actor_id.slice(-6);$("assignee").append(option);}
  if(reset&&selected)$("assignee").value=selected.current.owner_actor_id;
  $("more-assignees").hidden=!assigneeCursor;
}
function actionFields(){const action=$("action").value;$("assignment").hidden=action!=="assign";$("assignee").required=action==="assign";$("resolution").hidden=action!=="resolve";$("disposition").required=action==="resolve";}
async function loadEvents(reset){
  const page=await api("/"+cfg.caseId+"/events?limit=25"+(!reset&&eventCursor?"&cursor="+encodeURIComponent(eventCursor):""));
  if(reset)$("events").replaceChildren();eventCursor=page.next_cursor;
  for(const event of page.items){const li=document.createElement("li"),heading=document.createElement("h4"),context=document.createElement("p"),reason=document.createElement("p");
    heading.textContent=event.revision+" · "+(actionNames[event.action]||title(event.action));context.textContent=name(event.actor_id)+" · "+new Date(event.occurred_at).toLocaleString()+" · "+title(event.status);
    reason.textContent=event.reason;li.append(heading,context,reason);if(event.disposition){const disposition=document.createElement("p");disposition.textContent="Disposition: "+title(event.disposition);li.append(disposition);}$("events").append(li);}
  $("more-events").hidden=!eventCursor;
}
async function loadDetail(){
  const data=await api("/"+cfg.caseId);selected=data.case;labels=data.member_labels;$("quality-link").hidden=!data.can_view_source;
  text("heading","Saved investigation");$("case-list").hidden=true;$("case-detail").hidden=false;$("facts").replaceChildren();
  pair($("facts"),"Status",title(selected.current.status));pair($("facts"),"Responsible person",name(selected.current.owner_actor_id));pair($("facts"),"Due date",selected.current.due_date||"Not set");pair($("facts"),"Current revision",String(selected.current.revision));
  const evidence=JSON.parse(selected.evidence_json);text("finding",evidence.issue.issue.message);$("source-facts").replaceChildren();pair($("source-facts"),"Severity",title(evidence.issue.issue.severity));pair($("source-facts"),"Rule",evidence.issue.rule_version);pair($("source-facts"),"Recovery",evidence.issue.issue.recovery);
  text("references",JSON.stringify({case_id:selected.case_id,validation_run_id:selected.validation_run_id,issue_ordinal:selected.issue_ordinal,evidence_sha256:selected.evidence_sha256,artifact_sha256:evidence.run.artifact_sha256},null,2));
  $("quality-link").href=cfg.base.replace(/\/cases$/,"")+"/validation-runs/"+selected.validation_run_id+"/review";
  $("action").replaceChildren();for(const action of data.actions){const option=document.createElement("option");option.value=action;option.textContent=actionNames[action];$("action").append(option);}
  $("action-form").hidden=!data.actions.length;$("permission-note").hidden=!!data.actions.length;$("due").value=selected.current.due_date||"";actionFields();
  if(data.actions.includes("assign"))await loadAssignees(true);
  await loadEvents(true);
}
async function refresh(){if(busy||pending)return;lock(true);error("");text("status","Loading saved evidence…");try{
  if(cfg.caseId)await loadDetail();else if(cfg.source){$("case-list").hidden=true;$("create").hidden=false;text("source-summary",cfg.source.message);}else await listCases(true);
  text("status","Current workspace evidence loaded.");}catch(failure){error(failure.message);text("status","");}finally{lock(false);}}
async function sendPending(){if(busy||!pending)return;lock(true);error("");text("status","Saving investigation…");try{
  const access=await api("/session");if(access.actor_id!==pending.actorId)throw {message:"Sign in to the original account before confirming this request.",uncertain:true};cfg.csrf=access.csrf_token;
  const result=await api(pending.path,{method:"POST",headers:{"Content-Type":"application/json","X-CSRF-Token":cfg.csrf,"Idempotency-Key":pending.key},body:pending.body});
  if(!result||typeof result.case_id!=="string"||!(/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i).test(result.case_id)||!Number.isInteger(result.revision)||result.revision<1||result.revision>2000)throw {message:"The save response could not be confirmed. Retry the same request.",uncertain:true};
  pending=null;$("action-reason").value="";$("create-reason").value="";text("status","Saved.");try{location.assign(cfg.base+"/"+encodeURIComponent(result.case_id)+"/review");}catch{text("status","Saved. Use the Investigations link to open the recorded case.");}
 }catch(failure){error(failure.message);if(failure.uncertain)pending.uncertain=true;if(!pending.uncertain)pending=null;text("status",pending?"Result unconfirmed. Keep this page open and retry the same request.":"No new action was confirmed. Review the message before trying again.");}finally{lock(false);}}
$("all-cases").href=cfg.base+"/review";$("refresh").addEventListener("click",refresh);$("retry").addEventListener("click",sendPending);$("action").addEventListener("change",actionFields);
$("work-filters").addEventListener("submit",event=>{event.preventDefault();if(busy||pending)return;const query=new URLSearchParams();for(const [key,id] of [["q","work-query"],["owner","work-owner"],["status","work-status"],["due","work-due"]]){const value=$(id).value.trim();if(value&&value!=="all")query.set(key,value);}workQuery=query.size?"&"+query.toString():"";caseCursor=null;refresh();});
$("clear-filters").addEventListener("click",()=>{if(busy||pending)return;$("work-filters").reset();workQuery="";caseCursor=null;refresh();});
$("create-form").addEventListener("submit",event=>{event.preventDefault();if(busy||pending)return;const payload={validation_run_id:cfg.source.run,issue_ordinal:cfg.source.issue,reason:$("create-reason").value};if($("create-due").value)payload.due_date=$("create-due").value;pending={key:crypto.randomUUID(),path:"",body:JSON.stringify(payload),actorId:cfg.actorId,uncertain:false};sendPending();});
$("action-form").addEventListener("submit",event=>{event.preventDefault();if(busy||pending||!selected)return;const payload={expected_revision:selected.current.revision,action:$("action").value,reason:$("action-reason").value};if(payload.action==="assign"){payload.owner_actor_id=$("assignee").value;payload.due_date=$("due").value||null;}if(payload.action==="resolve")payload.disposition=$("disposition").value;pending={key:crypto.randomUUID(),path:"/"+cfg.caseId+"/events",body:JSON.stringify(payload),actorId:cfg.actorId,uncertain:false};sendPending();});
for(const [id,operation] of [["more-cases",()=>listCases(false)],["more-events",()=>loadEvents(false)],["more-assignees",()=>loadAssignees(false)]])$(id).addEventListener("click",async()=>{if(busy||pending)return;lock(true);try{await operation();}catch(failure){error(failure.message);}finally{lock(false);}});
window.addEventListener("beforeunload",event=>{if(pending){event.preventDefault();event.returnValue="";}});refresh();
