import {test} from 'node:test';
import assert from 'node:assert/strict';
import {Vector3} from 'three';
import {authoredPiece} from '../web/wardrobe_textiles.js';
import {constraints,invalidate} from '../web/textile_physics.js';
import {beginShell} from '../web/textile_shell.js';
import {PRESETS} from '../web/textile_presets.js';
import {constrainedMaterialProposal} from '../web/textile_global_step.js';
import {runPhysicalSync} from '../web/textile_async.js';
const V=(...x)=>new Vector3(...x);
function article(){
 const m=authoredPiece('panel',PRESETS.cotton,[V(0,.01,0),V(.03,.01,0),V(0,.01,.03)],{faces:[[0,1,2]],uv:[[0,0],[1,0],[0,1]]}).m;m.integration={shell:'coupled-implicit'};invalidate(m);return m;
}
test('global implicit proposal detects crossing and accepts only a clear final position',()=>{
 const m=article(),s=constraints(m),dt=1/45;
 // Inertial prediction moves through an actual plane; the previous
 // accepted state is retained as the nonlinear solver initial guess.
 m.p.forEach(p=>p.y-=.03);beginShell(s,dt);m.p.forEach((p,i)=>p.copy(m.prev[i]));
 const samples=[];
 const query=(nodes,travel,stage)=>{
   const rows=[];
   for(let i=0;i<nodes.length;i++)if(nodes[i].y<.001)
     rows.push({gradient:new Map([[i,V(0,1,0)]]),depth:.001-nodes[i].y});
   const feasible=rows.every(r=>r.depth<=1e-8);
   samples.push({endpoint:stage?.endpoint,moving:travel.some(x=>x!==0),
     heights:nodes.map(p=>p.y),count:rows.length,feasible});
   return {rows,feasible};
 };
 const r=runPhysicalSync(constrainedMaterialProposal([s],[],dt,()=>3000,query,{sweeps:40,tolerance:1e-8}));
 assert.ok(r.accepted);assert.ok(r.after<r.before);
 assert.ok(samples.some(x=>x.moving&&!x.feasible&&x.count===3));
 const last=samples.at(-1);
 assert.deepEqual(last.heights,m.p.map(p=>p.y));assert.ok(last.feasible);
 if(samples[0].endpoint===true){
   // With relinearization, a shorter step may clear the plane with
   // no retained rows. Discarded witnesses must not become reactions.
   assert.equal(r.discoveredRows,samples.reduce((n,x)=>n+x.count,0));
   assert.ok(r.discoveredRows>0);
   assert.equal(last.endpoint,true);assert.equal(last.moving,false);
   assert.equal(samples.at(-2).endpoint,false);
   assert.deepEqual(samples.at(-2).heights,last.heights);
   if(!r.rows)assert.deepEqual(r.reactions,[]);
 }else{
   assert.ok(r.rows>0);
   assert.ok(r.reactions.some(x=>x.impulseNs>0));
 }
 assert.ok(m.p.every(p=>p.y>=.001-1e-8&&p.y<.01));
});
test('global implicit owner attachment uses actual load without an artificial fixed point',()=>{
 const m=article(),s=constraints(m),dt=1/45;beginShell(s,dt);
 const links=[{a:{m,f:[0],w:[1]},h:{goal:V(.015,.013,0),stiffnessNPerM:3000}}];
 const r=runPhysicalSync(constrainedMaterialProposal([s],links,dt,h=>h.stiffnessNPerM,()=>({rows:[],feasible:true}),{sweeps:12}));
 assert.ok(r.accepted);assert.ok(m.p[0].x>0);assert.ok(m.p[1].x>.03);assert.ok(r.after<r.before);
});
