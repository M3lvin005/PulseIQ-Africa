// Offline state verification of the shipped client; no browser or network.
import assert from "node:assert/strict";
import {readFile} from "node:fs/promises";
import vm from "node:vm";

const source=await readFile(new URL("../src/pulseiq/assets/intake/review.js",import.meta.url),"utf8");
const actor="00000000-0000-0000-0000-000000000001",other="00000000-0000-0000-0000-000000000009";
const version="00000000-0000-0000-0000-000000000002",dataset="00000000-0000-0000-0000-000000000003";
const key="00000000-0000-0000-0000-000000000004",base="/api/v1/organizations/00000000-0000-0000-0000-000000000005/workspaces/00000000-0000-0000-0000-000000000006/intake";
const uploadOrigin="https://quarantine.s3.eu-west-1.amazonaws.com";
class Element{
  constructor(){this.textContent="";this.value="";this.children=[];this.hidden=false;this.disabled=false;this.checked=true;this.events=new Map();}
  addEventListener(name,fn){this.events.set(name,fn);}
  append(...items){this.children.push(...items);}
  replaceChildren(...items){this.children=items;}
  focus(){this.focused=true;}
  reset(){}
}
const json=(status,value)=>({ok:status>=200&&status<300,status,async json(){return value;}});
function harness(){
  const elements=new Map(),writes=[],state={actor,mode:"lost",commits:0,sessions:0,uploadMode:"lost"};let beforeUnload;
  const get=id=>{if(!elements.has(id))elements.set(id,new Element());return elements.get(id);};
  get("config").textContent=JSON.stringify({base,actor,uploadOrigin});
  const document={getElementById:get,createElement:()=>new Element(),createTextNode:text=>({textContent:text})};
  const result=()=>({dataset_id:dataset,dataset_version_id:version,status:"uploaded",upload:null});
  const context=vm.createContext({document,window:{addEventListener(name,fn){if(name==="beforeunload")beforeUnload=fn;}},
    crypto:{randomUUID:()=>key},Uint8Array,FormData:class{constructor(){this.entries=[];}append(...items){this.entries.push(items);}},
    async fetch(path,options={}){
      if(path===uploadOrigin+"/"){writes.push({path,...options});if(state.uploadMode==="lost")throw new Error("Lost storage result");return json(201,{});}
      if(path===base+"/session"){state.sessions++;return json(200,{actor_id:state.actor,csrf:"fresh-"+state.sessions});}
      if(path===base+"/status")return json(200,{versions:[]});
      if(path.startsWith(base+"/status?"))return json(200,{...result(),fields:[],jobs:[],validation_run_id:null});
      writes.push({path,...options});
      if(state.mode==="lost"){state.commits=1;throw new Error("Lost committed response");}
      if(state.mode==="later422")return json(422,{error:{code:"invalid_fields"}});
      if(state.mode==="wrong-version")return json(200,{...result(),dataset_version_id:other});
      if(state.mode==="wrong-dataset")return json(200,{...result(),dataset_id:other});
      if(state.mode==="upload")return json(200,{...result(),status:"upload_pending",upload:{url:uploadOrigin+"/",fields:{key:"private-exact-key"}}});
      if(state.mode==="bad-upload")return json(200,{...result(),upload:{url:"https://attacker.example/",fields:{}}});
      state.commits=1;return json(200,result());
    }});
  vm.runInContext(source+"\nglobalThis.inspect={pending:()=>pending,upload:()=>uploadIntent,start,send,refresh,getBusy:()=>busy};",context);
  return {get,state,writes,client:context.inspect,async tick(){await new Promise(resolve=>setImmediate(resolve));},beforeUnload:()=>beforeUnload};
}
const payload={dataset_id:dataset,source_filename:"business.csv",content_length:100,checksum_sha256:"a".repeat(64),save_confirmed:true};
{
  const h=harness();await h.tick();
  await h.client.start("reserve",payload,null);
  const pending=h.client.pending(),body=pending.body;
  assert(pending.uncertain&&h.state.commits===1);
  assert(h.get("upload-fields").disabled);
  h.state.mode="later422";await h.client.send();
  assert.equal(h.client.pending(),pending,"A later known rejection cannot discard an earlier unknown committed save");
  h.state.actor=other;const count=h.writes.length;await h.client.send();
  assert.equal(h.writes.length,count,"Changed account must not retry the original save");
  h.state.actor=actor;h.state.mode="success";await h.client.send();
  assert.equal(h.client.pending(),null);
  assert.equal(h.state.commits,1);
  assert(h.writes.every(write=>write.body===body&&write.headers["Idempotency-Key"]===key));
  assert(h.writes.at(-1).headers["X-CSRF-Token"].startsWith("fresh-"));
}
for(const mode of ["wrong-dataset","bad-upload"]){
  const h=harness();await h.tick();h.state.mode=mode;
  await h.client.start("reserve",payload,null);
  assert(h.client.pending(),"Malformed or unbound success must retain the original save intent");
  assert(h.get("retry").focused);
}
{
  const h=harness();await h.tick();h.state.mode="wrong-version";
  await h.client.start("mapping",{dataset_version_id:version},version);
  assert(h.client.pending());
  let prevented=false;const event={preventDefault(){prevented=true;}};h.beforeUnload()(event);
  assert(prevented,"Unknown saves must warn before losing page-memory retry state");
}
{
  const h=harness();await h.tick();h.state.mode="upload";
  await h.client.start("reserve",payload,null);
  assert(h.client.upload(),"Lost object-store response must retain the same upload intent");
  const upload=h.writes.find(write=>write.path===uploadOrigin+"/");
  assert.equal(upload.credentials,"omit");assert.equal(upload.redirect,"error");
  assert(!upload.headers,"App session/CSRF credentials must never be sent to object storage");
  assert(!h.get("complete").hidden,"Users can verify an unknown upload instead of creating another reservation");
  h.state.mode="success";
  await h.client.start("complete",{dataset_version_id:version},version);
  assert.equal(h.client.upload(),null);
  assert.equal(h.client.pending(),null);
}
console.log("Saved intake client checks passed: explicit intent, lost saves/uploads, account binding and exact retries.");
