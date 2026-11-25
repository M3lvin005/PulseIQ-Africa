// Offline client-state tests. No browser, network connection or production data is used.
import assert from "node:assert/strict";
import {readFile} from "node:fs/promises";
import {randomUUID} from "node:crypto";
import vm from "node:vm";

const source=await readFile(new URL("../src/pulseiq/assets/cases/review.js",import.meta.url),"utf8");
const actor="00000000-0000-0000-0000-000000000012",caseId="00000000-0000-0000-0000-000000000099";
class Element{
  constructor(){this.textContent="";this.value="";this.children=[];this.hidden=false;this.disabled=false;this.handlers=new Map();}
  addEventListener(name,handler){this.handlers.set(name,handler);}
  append(...children){this.children.push(...children);}
  replaceChildren(...children){this.children=[...children];}
  reset(){}
  get options(){return this.children;}
}
async function harness(){
  const elements=new Map(),get=id=>{if(!elements.has(id))elements.set(id,new Element());return elements.get(id);};
  const config={base:"https://example.invalid/cases",caseId:null,source:{run:"run",issue:1,message:"<script>untrusted finding</script>"},csrf:"old-csrf",actorId:actor};
  get("config").textContent=JSON.stringify(config);
  const state={expired:false,actor,drop:true,malformed:false,reject:false,writes:[],reads:[],committed:new Map(),navigation:[],csrf:0};
  const response=(status,data)=>({ok:status>=200&&status<300,status,json:async()=>data});
  const context=vm.createContext({
    document:{getElementById:get,createElement:()=>new Element()},
    window:{addEventListener(){}},location:{assign:url=>state.navigation.push(url)},crypto:{randomUUID},
    setTimeout,clearTimeout,AbortController,URLSearchParams,console,
    fetch:async(url,options)=>{
      if(url.endsWith("/session"))return state.expired?response(401,{error:{code:"authentication_required"}}):response(200,{actor_id:state.actor,csrf_token:"fresh-csrf-"+(++state.csrf)});
      if(!options.method){state.reads.push(url);return response(200,{items:[],next_cursor:null});}
      assert.equal(options.method,"POST");
      state.writes.push({key:options.headers["Idempotency-Key"],body:options.body,csrf:options.headers["X-CSRF-Token"]});
      if(state.reject)return response(422,{error:{code:"invalid_case_reason"}});
      const prior=state.committed.get(options.headers["Idempotency-Key"]);
      if(prior)assert.equal(prior,options.body);else state.committed.set(options.headers["Idempotency-Key"],options.body);
      if(state.drop){state.drop=false;throw new Error("Simulated response loss after commit");}
      return response(200,state.malformed?{}:{case_id:caseId,revision:1});
    }
  });
  await vm.runInContext(source,context);
  return {state,get,context,pending:()=>vm.runInContext("pending",context),
    retry:()=>vm.runInContext("sendPending()",context),
    submit:async()=>{get("create-reason").value="Inspect the original finding with source context.";get("create-form").handlers.get("submit")({preventDefault(){}});await new Promise(resolve=>setImmediate(resolve));}};
}

{
  const test=await harness();
  assert.equal(test.get("source-summary").textContent,"<script>untrusted finding</script>");
  await test.submit();
  const original=test.pending();
  assert(original&&original.uncertain);
  assert(test.get("create-fields").disabled);
  assert.equal(test.state.committed.size,1);
  test.state.expired=true;
  await test.retry();
  assert.equal(test.pending(),original,"An expired session must not discard an earlier unknown result");
  assert.equal(test.state.writes.length,1);
  test.state.expired=false;test.state.actor="00000000-0000-0000-0000-000000000013";
  await test.retry();
  assert.equal(test.state.writes.length,1,"A changed account must not replay another actor's request");
  assert.equal(test.pending(),original);
  test.state.actor=actor;
  await test.retry();
  assert.equal(test.pending(),null);
  assert.equal(test.state.writes.length,2);
  assert.equal(test.state.writes[0].key,test.state.writes[1].key);
  assert.equal(test.state.writes[0].body,test.state.writes[1].body);
  assert.notEqual(test.state.writes[0].csrf,test.state.writes[1].csrf);
  assert.equal(test.state.committed.size,1);
  assert.equal(test.state.navigation[0],"https://example.invalid/cases/"+caseId+"/review");
}
{
  const test=await harness();test.state.drop=false;test.state.malformed=true;
  await test.submit();assert(test.pending()&&test.pending().uncertain);assert.equal(test.state.navigation.length,0);
  test.state.malformed=false;await test.retry();assert.equal(test.state.committed.size,1);assert.equal(test.pending(),null);
}
{
  const test=await harness();test.state.drop=false;test.state.reject=true;
  await test.submit();assert.equal(test.pending(),null);assert.equal(test.get("create-fields").disabled,false);
  assert.equal(test.state.committed.size,0);
}
console.log("Saved-case client recovery checks passed: response loss, expiry, account change, malformed success and known rejection.");
{
  const test=await harness();vm.runInContext("cfg.source=null",test.context);
  for(const [id,value] of Object.entries({"work-query":"risk & review","work-owner":"mine","work-status":"active","work-due":"overdue"}))test.get(id).value=value;
  test.get("work-filters").handlers.get("submit")({preventDefault(){}});
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(test.state.reads.at(-1),"https://example.invalid/cases?limit=25&q=risk+%26+review&owner=mine&status=active&due=overdue");
  assert.match(test.get("empty").textContent,/match these filters/);
  test.get("clear-filters").handlers.get("click")();await new Promise(resolve=>setImmediate(resolve));
  assert.equal(test.state.reads.at(-1),"https://example.invalid/cases?limit=25");
}
console.log("Saved-team work filters preserve literal search text and clear pagination.");
