// Execute the shipped aggregate chart offline; no browser or network is used.
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import vm from "node:vm";

const source=readFileSync(new URL("../src/pulseiq/assets/analysis/review.js",import.meta.url),"utf8");
class Element {
  constructor(tag="div"){this.tag=tag;this.children=[];this.attributes={};this.events={};this.value="";this.textContent="";this.dataset={};this.classes=new Set();this.classList={toggle:(name,enabled)=>enabled?this.classes.add(name):this.classes.delete(name)};}
  append(...items){this.children.push(...items);}
  replaceChildren(...items){this.children=items;}
  setAttribute(name,value){this.attributes[name]=String(value);}
  removeAttribute(name){delete this.attributes[name];}
  addEventListener(name,callback){this.events[name]=callback;}
}
function harness(monthly){
  const elements=new Map();
  const get=id=>{if(!elements.has(id))elements.set(id,new Element());return elements.get(id);};
  get("chart-window").value="all";get("chart-mode").value="line";
  const rows=monthly.map(point=>{const row=new Element("tr");row.dataset.month=point.month;return row;});
  const document={getElementById:get,createElement:tag=>new Element(tag),createElementNS:(_,tag)=>new Element(tag),querySelectorAll:()=>rows};
  vm.runInNewContext(source,{document,analysisConfig:{monthly,currency:"NGN"}});
  const all=()=>{const values=[];function visit(node){values.push(node);node.children.forEach(visit);}visit(get("monthly-chart"));return values;};
  const change=(id,value)=>{get(id).value=value;get(id).events.change();};
  return {get,rows,all,change};
}
const gap=harness([
  {month:"2026-01",transaction_value:10,records:1},
  {month:"2026-02",transaction_value:null,records:null},
  {month:"2026-03",transaction_value:30,records:1},
]);
assert.equal(gap.all().filter(node=>node.tag==="polyline").length,0,"A missing month must break a line");
assert.match(gap.get("chart-comparison").textContent,/unavailable/);
gap.change("chart-mode","bridge");
assert.equal(gap.all().filter(node=>node.tag==="rect").length,0,"No bridge may cross missing February");
assert.match(gap.get("chart-selection").textContent,/no adjacent observed/);
gap.change("comparison-month","2026-01");
assert.match(gap.get("chart-comparison").textContent,/20 NGN/);
assert.match(gap.get("chart-comparison").textContent,/200.00%/);
gap.change("chart-month","2026-02");
assert.match(gap.get("chart-selection").textContent,/unavailable/);
assert.equal(gap.rows[1].attributes["aria-current"],"true");

const bridge=harness([
  {month:"2026-01",transaction_value:0,records:1},
  {month:"2026-02",transaction_value:20,records:2},
  {month:"2026-03",transaction_value:-10,records:1},
]);
bridge.change("chart-mode","bridge");
assert.equal(bridge.all().filter(node=>node.tag==="rect").length,2);
const first=bridge.all().find(node=>node.tag==="rect");
first.events.click();
assert.equal(bridge.get("chart-month").value,"2026-02");
bridge.change("comparison-month","2026-01");
assert.match(bridge.get("chart-comparison").textContent,/comparison value is zero/);
bridge.change("chart-mode","bar");
assert.equal(bridge.all().filter(node=>node.tag==="rect").length,3,"Observed zero must remain an observation");

const windowed=harness(Array.from({length:8},(_,index)=>({month:`2026-${String(index+1).padStart(2,"0")}`,transaction_value:index===1?10000:index,records:1})));
windowed.change("chart-window","6");windowed.change("chart-mode","bridge");
for(const node of windowed.all())for(const value of Object.values(node.attributes))assert(!/NaN|Infinity/.test(value));
assert.equal(windowed.get("chart-month").children.length,6);
assert(windowed.all().some(node=>node.tag==="text"&&node.textContent==="10000"),"Pre-window bridge baseline must remain in the scale");
console.log("Saved analysis chart checks passed: gaps, adjacent bridges, linked inspection, comparison denominator and window scale.");
