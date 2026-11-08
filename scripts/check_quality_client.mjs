// Offline quality-to-case bridge checks; no browser or network access is used.
import assert from "node:assert/strict";
import {readFile} from "node:fs/promises";
import vm from "node:vm";

const script=await readFile(new URL("../src/pulseiq/assets/quality/review.js",import.meta.url),"utf8");
class Element{
  constructor(){this.children=[];this.textContent="";this.value="";this.hidden=false;this.handlers=new Map();}
  append(...elements){this.children.push(...elements);}
  replaceChildren(...elements){this.children=[...elements];}
  addEventListener(name,handler){this.handlers.set(name,handler);}
  querySelectorAll(){return [];}
  focus(){}
}
const base="https://example.invalid/validation-runs/00000000-0000-0000-0000-000000000003";
const item={issue_ordinal:1,rule_version:"quality/1",issue:{code:"duplicate_rows",severity:"warn",dimension:"uniqueness",
  message:"Duplicate rows <script>not markup</script>",recovery:"Review the original records.",column:"transaction_id",
  count:2,affected_capabilities:[],masked_examples:[],override_allowed:true}};
for(const enabled of [false,true]){
  const elements=new Map(),get=id=>{if(!elements.has(id))elements.set(id,new Element());return elements.get(id);};
  const context=vm.createContext({
    config:{base,csrf:"test-csrf",caseApi:enabled?"https://example.invalid/cases":null},
    document:{getElementById:get,createElement:()=>new Element()},window:{addEventListener(){}},AbortSignal,
    fetch:async url=>({ok:true,status:200,json:async()=>{
      if(url.endsWith("/metadata"))return {can_acknowledge:true,can_investigate:enabled,run:{dataset_version_id:"version",
        completed_at:"2026-11-03T00:00:00Z",scope:{validation_run_id:"run"},row_count:10,column_count:2,dimensions:[],capabilities:[]}};
      if(url.endsWith("/quality"))return {validation_run_id:"run",dataset_version_id:"version",evaluated_at:"2026-11-03T00:00:00Z",status:"warn"};
      return {items:url.includes("/overrides")?[]:[item],next_cursor:null};
    }})
  });
  await vm.runInContext(script,context);
  assert.equal(get("error").hidden,true);
  await vm.runInContext("showIssue("+JSON.stringify(item)+", true)",context);
  assert.equal(get("finding").textContent,item.issue.message);
  assert.equal(get("acknowledge").hidden,false,"The case link must not break warning acknowledgement");
  assert.equal(get("investigate").hidden,!enabled);
  if(enabled)assert.equal(get("investigate").href,"https://example.invalid/cases/review?run=00000000-0000-0000-0000-000000000003&issue=1");
  assert.equal(get("history-status").textContent,"No acknowledgements recorded.");
}
console.log("Quality client checks passed: finding selection, acknowledgement state and optional investigation link.");
