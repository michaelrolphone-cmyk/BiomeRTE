import assert from 'node:assert/strict';
import {webcrypto} from 'node:crypto';
import {readFileSync} from 'node:fs';
const {mountSenseNovaRoom}=await import('data:text/javascript;base64,'+readFileSync(new URL('../web/sensenova-ui.js',import.meta.url)).toString('base64'));
Object.defineProperty(globalThis,'crypto',{value:webcrypto});
class Node {
 constructor(){this.value='';this.textContent='';this.children=[];this.disabled=false;}
 replaceChildren(...children){this.children=children;this.value=children[0]?.value||'';}
 append(...children){this.children.push(...children);}
}
const elements=new Map();const get=id=>{if(!elements.has(id))elements.set(id,new Node());return elements.get(id)};
globalThis.document={getElementById:get,createElement:()=>new Node()};
globalThis.Option=class extends Node{constructor(text,value){super();this.textContent=text;this.value=value}};
const store=new Map();globalThis.sessionStorage={setItem:(k,v)=>store.set(k,v),getItem:k=>store.get(k)};
const realTimeout=globalThis.setTimeout;globalThis.setTimeout=()=>0;
let calls=[],rows=new Map(),commands=[];
const json=value=>({json:async()=>value});
async function api(path,opts){
 calls.push([path,opts]);
 if(path==='/api/sensenova/rented')return json({sessions:[{id:'session',gpu:'GTX 1080',status:'ready',rate:.04}]});
 if(path==='/api/sensenova/command'){
   const body=JSON.parse(opts.body);commands.push(body);
   const r={id:body.commandId,status:'operation-complete',executed:true,selected:{action:'walk',target:'fixture'},actualResult:'arrived',remainingGoal:'fixture goal',changes:{body:{x:{before:0,after:1}}}};
   rows.set(r.id,r);return json(r);
 }
 if(path.startsWith('/api/sensenova/command/'))return json(rows.get(path.split('/').at(-1)));
 throw Error('Unexpected route '+path)
}
const drain=()=>new Promise(r=>setImmediate(r));
const ui=mountSenseNovaRoom(api);
const fixture={residentMind:{novaGoal:{revision:15,goal:'  Inspect <fixture> & return.\nKeep it in view.  ',state:'yielded',expectedEffect:'Private expectation'}}};
ui.setActive(true,fixture);await drain();
assert.equal(get('sensenova-last-instruction').textContent,fixture.residentMind.novaGoal.goal);
assert.equal(get('sensenova-instruction-status').textContent,'Yielded');
const before=calls.length;
ui.renderInstruction({residentMind:{novaGoal:{revision:16,goal:'Look elsewhere.',state:'active'}}});
assert.equal(get('sensenova-last-instruction').textContent,'Look elsewhere.');
assert.equal(get('sensenova-instruction-status').textContent,'');
assert.equal(calls.length,before);
ui.renderInstruction({residentMind:{}});
assert.equal(get('sensenova-last-instruction').textContent,'No instruction issued yet.');
ui.renderInstruction(fixture);

get('sensenova-command').value='  Walk toward fixture.  ';get('sensenova-command').oninput();
assert.equal(get('sensenova-send').disabled,false);
get('sensenova-form').onsubmit({preventDefault(){}});await drain();await drain();
assert.equal(commands[0].command,'  Walk toward fixture.  ');
assert.equal(get('sensenova-last-instruction').textContent,fixture.residentMind.novaGoal.goal);
assert.equal(get('sensenova-command').value,commands[0].command);
assert.equal(get('sensenova-status').textContent,'Native operation finished');
assert.match(get('sensenova-operation').textContent,/walk/);assert.match(get('sensenova-effect').textContent,/Actual result: arrived/);
assert.equal(get('sensenova-changes').children.length,1);
assert.equal(get('sensenova-continue').disabled,false);get('sensenova-continue').onclick();await drain();await drain();
assert.equal(commands[1].continueFrom,commands[0].commandId);
const latest=rows.get(commands[1].commandId);
Object.assign(latest,{status:'input-accepted',outcome:{action:'phone',ok:true},changes:{},actualResult:'Tap accepted'});
get('sensenova-refresh').onclick();await drain();await drain();
assert.equal(get('sensenova-status').textContent,'Android accepted input');
assert.doesNotMatch(get('sensenova-effect').textContent,/succeeded|complete/i);
assert.equal(get('sensenova-continue').disabled,false);
Object.assign(latest,{status:'no-change-observed',outcome:{action:'walk',ok:true},actualResult:'No measured physical state change.'});
get('sensenova-refresh').onclick();await drain();await drain();
assert.equal(get('sensenova-status').textContent,'No physical change measured');
assert.doesNotMatch(get('sensenova-effect').textContent,/succeeded|complete/i);
assert.equal(get('sensenova-continue').disabled,false);
assert.ok(!calls.some(([path])=>path==='/api/thread'||path.startsWith('/api/phone')));
ui.setActive(false);globalThis.setTimeout=realTimeout;
console.log('SenseNova owner UI command, exact text, receipt, continuation and route isolation passed');
