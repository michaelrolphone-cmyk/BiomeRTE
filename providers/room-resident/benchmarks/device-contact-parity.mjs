import assert from 'node:assert/strict';
import {spawnSync} from 'node:child_process';
import {assemblePattern} from '../web/sewn-pattern.js';
import {PRESETS} from '../web/textile_presets.js';
import {constraints} from '../web/textile_physics.js';
import {softContacts,exportContactOrder} from '../web/textile_contact.js';
import {encodeVariationalShell,encodeSewnContactTree,devicePacket,command,readDeviceReply} from '../web/textile_device_solver.js';
const dt=1/240;
const panel=(id,z,offset=0)=>({id,material:'cotton',p:[[offset,0.5,z],[offset+.02,.5,z],[offset,.52,z],[offset+.02,.52,z]],uv:[[0,0],[.02,0],[0,.02],[.02,.02]],faces:[[0,1,2],[1,3,2]]});
const m=assemblePattern({panels:[panel('a',0),panel('b',.0015,.007)],seams:[]},'self',PRESETS.cotton);
const sh=constraints(m);
for(let i=4;i<m.p.length;i++){m.p[i].z=-.0002;m.p[i].x+=.001;}
softContacts([m],constraints,dt,null,{},null,true);
const order=exportContactOrder(m);
const evaluate=workspace=>{const q=devicePacket([encodeVariationalShell(m,dt),encodeSewnContactTree(m,order,workspace),command(7,{dt}),command(4),command(7,{dt}),command(5)]);
const child=spawnSync(process.argv[2]??'/tmp/room-variational-device-portable',[],{input:q});
if(child.status!==0)throw Error(child.stderr.toString());
let {end}=readDeviceReply(child.stdout,0,{state:false});const one=readDeviceReply(child.stdout,end);const two=readDeviceReply(child.stdout,one.end);
assert.deepEqual(one.result.p,two.result.p);
return one.result;};
const one={result:evaluate(0)},parallel=evaluate(128),overflow=evaluate(1);
for(const mode of [parallel,overflow]){assert.deepEqual(mode.p,one.result.p);assert.deepEqual(mode.prev,one.result.prev);assert.equal(mode.energy,one.result.energy);}
const expected=softContacts([m],constraints,dt,null,{});
assert.ok(expected.vertexFace+expected.edgeEdge>0);
const error=Math.max(...m.p.flatMap(v=>v.toArray()).map((n,i)=>Math.abs(n-one.result.p[i])));
assert.equal(one.result.accepted,expected.vertexFace);assert.equal(one.result.tries,expected.edgeEdge);
assert.ok(error<1e-12);assert.ok(Math.abs(one.result.energy-expected.normalImpulseNs)<1e-12);
console.log(JSON.stringify({scope:'Ordered sewn self-contact kernel only; no moving-body/capsule/outer interval acceptance',device:one.result.device,vertexFace:expected.vertexFace,edgeEdge:expected.edgeEdge,normalImpulseNs:expected.normalImpulseNs,previousExact:m.prev.flatMap(v=>v.toArray()).every((v,i)=>v===one.result.prev[i]),positionErrorM:error,dependencyLayersAndOverflowExact:true}));

import {Vector3} from 'three';
import {beginShell,solveShell,endShell,shellEnergy} from '../web/textile_shell.js';
import {stepCommand} from '../web/textile_device_solver.js';
const layered=assemblePattern({panels:[panel('a',0),panel('b',.0007,.007)],seams:[]},'loaded-self',PRESETS.cotton);
const ls=constraints(layered);layered.stepSeconds=dt;
for(let i=4;i<layered.p.length;i++)layered.prev[i].z+=.0004;
softContacts([layered],constraints,dt,null,{},null,true);
const lo=exportContactOrder(layered);
const integratedPacket=devicePacket([encodeVariationalShell(layered,dt),encodeSewnContactTree(layered,lo,256),stepCommand(layered,dt,6,0),command(5)]);
const native=spawnSync(process.argv[2]??'/tmp/room-variational-device-portable',[],{input:integratedPacket});
if(native.status!==0)throw Error(native.stderr.toString());
const init=readDeviceReply(native.stdout,0,{state:false}),actual=readDeviceReply(native.stdout,init.end).result;
const drag=Math.exp(-ls.r.drag*dt);
for(let i=0;i<layered.p.length;i++){const p=layered.p[i],old=layered.prev[i],delta=p.clone().sub(old).multiplyScalar(drag);old.copy(p);p.add(delta);}
beginShell(ls,dt);let count=0,load=0;
for(let pass=0;pass<6;pass++){solveShell(ls,dt);if(pass===2||pass===5){const r=softContacts([layered],constraints,dt);count+=r.vertexFace+r.edgeEdge;load+=r.normalImpulseNs;}}
endShell(ls,dt);
const posErr=Math.max(...layered.p.flatMap(v=>v.toArray()).map((v,i)=>Math.abs(v-actual.p[i]))),historyErr=Math.max(...layered.relaxedStrain.map((v,i)=>Math.abs(v-actual.history[i])));
assert.ok(count>0);assert.ok(posErr<1e-12);assert.ok(historyErr<1e-12);
const e=shellEnergy(ls,dt),gravity=e.gravityJ;
assert.ok(Math.abs(actual.energy-(e.totalJ-gravity))<1e-10);
console.log(JSON.stringify({scope:'Combined native variational prediction, six sweeps, actual ordered self-contact, constitutive history; outer work acceptance not yet ported',device:actual.device,contacts:count,normalImpulseNs:load,positionErrorM:posErr,historyError:historyErr,energyErrorJ:Math.abs(actual.energy-(e.totalJ-gravity))}));
