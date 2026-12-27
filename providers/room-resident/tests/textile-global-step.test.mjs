import {test} from 'node:test';
import assert from 'node:assert/strict';
import {Vector3} from 'three';
import {authoredPiece} from '../web/wardrobe_textiles.js';
import {constraints,invalidate} from '../web/textile_physics.js';
import {beginShell} from '../web/textile_shell.js';
import {PRESETS} from '../web/textile_presets.js';
import {constrainedMaterialProposal,connectedMaterialMetric} from '../web/textile_global_step.js';
import {runPhysicalSync} from '../web/textile_async.js';
const V=(...x)=>new Vector3(...x);
function article(){
 const m=authoredPiece('panel',PRESETS.cotton,[V(0,.01,0),V(.03,.01,0),V(0,.01,.03)],{faces:[[0,1,2]],uv:[[0,0],[1,0],[0,1]]}).m;m.integration={shell:'coupled-implicit'};invalidate(m);return m;
}
test('global implicit proposal adds actual swept constraint before accepting material motion',()=>{
 const m=article(),s=constraints(m),dt=1/45;
 // Inertial prediction moves through an actual plane; the previous
 // accepted state is retained as the nonlinear solver initial guess.
 m.p.forEach(p=>p.y-=.03);beginShell(s,dt);m.p.forEach((p,i)=>p.copy(m.prev[i]));
 const query=nodes=>{const rows=[];for(let i=0;i<nodes.length;i++)if(nodes[i].y<.001)rows.push({gradient:new Map([[i,V(0,1,0)]]),depth:.001-nodes[i].y});return {rows,feasible:rows.every(r=>r.depth<=1e-8)};};
 const r=runPhysicalSync(constrainedMaterialProposal([s],[],dt,()=>3000,query,{sweeps:40,tolerance:1e-8}));
 assert.ok(r.accepted);assert.ok(r.discoveredRows>0);assert.ok(r.after<r.before);
 assert.ok(m.p.every(p=>p.y>=.001-1e-8&&p.y<.01));
});
test('global implicit owner attachment uses actual load without an artificial fixed point',()=>{
 const m=article(),s=constraints(m),dt=1/45;beginShell(s,dt);
 const links=[{a:{m,f:[0],w:[1]},h:{goal:V(.015,.013,0),stiffnessNPerM:3000}}];
 const r=runPhysicalSync(constrainedMaterialProposal([s],links,dt,h=>h.stiffnessNPerM,()=>({rows:[],feasible:true}),{sweeps:12}));
 assert.ok(r.accepted);assert.ok(m.p[0].x>0);assert.ok(m.p[1].x>.03);assert.ok(r.after<r.before);
});

test('zero-gap true sewn spring retains exact isotropic tangent and equal-opposite material coupling',()=>{
 const a=article(),b=article();b.id='other';const sa=constraints(a),sb=constraints(b),dt=1/45,k=3000;beginShell(sa,dt);beginShell(sb,dt);
 const h={slack:0,stiffnessNPerM:k},links=[{a:{m:a,f:[0],w:[1]},b:{m:b,f:[0],w:[1]},h}];
 const measure=ls=>connectedMaterialMetric([sa,sb],ls,dt,()=>k),rest=measure(links),base=measure([]);
 assert.equal(rest.terms.length,base.terms.length+1);const term=rest.terms.at(-1);
 assert.equal(term.tangent[0][0],dt*dt*k);assert.equal(term.tangent[1][1],dt*dt*k);assert.equal(term.tangent[2][2],dt*dt*k);
 for(let i=0;i<rest.gradient.length;i++)assert.ok(Math.abs(rest.gradient[i]-base.gradient[i])<1e-15);
 const e=1e-7;a.p[0].x+=e;b.p[0].x-=e;const moved=measure(links),bare=measure([]);
 const force=(moved.gradient[0]-bare.gradient[0])/(2*e);
 assert.ok(Math.abs(force-dt*dt*k)<1e-7);
 assert.ok(Math.abs((moved.gradient[9]-bare.gradient[9])/(2*e)+dt*dt*k)<1e-7);
 h.slack=.001;a.p[0].x-=e;b.p[0].x+=e;assert.equal(measure(links).terms.length,measure([]).terms.length);
});


test('physical implicit time step preserves a true coincident sewn boundary under unequal loads',()=>{
 const a=article(),b=article();b.id='other';const sa=constraints(a),sb=constraints(b),dt=1/45;
 const link={a:{m:a,f:[0],w:[1]},b:{m:b,f:[0],w:[1]},h:{boundaryJoin:true,slack:0,stiffnessNPerM:3000}};
 a.p.forEach(p=>p.x+=.004);b.p.forEach(p=>p.x-=.002);beginShell(sa,dt);beginShell(sb,dt);
 for(const m of [a,b])m.p.forEach((p,i)=>p.copy(m.prev[i]));
 const observed=[];
 const query=()=>{observed.push(a.p[0].distanceTo(b.p[0]));return {rows:[],feasible:true};};
 const trace=[];
 const r=runPhysicalSync(constrainedMaterialProposal([sa,sb],[link],dt,()=>3000,query,{sweeps:12,trace:x=>trace.push(x)}));
 assert.ok(r.accepted);assert.ok(r.after<r.before);assert.ok(a.p[0].x>0);assert.equal(a.p[0].distanceTo(b.p[0]),0);
 assert.ok(observed.every(g=>g===0));assert.ok(trace.some(x=>x.phase==="assemblyManifold"&&x.joins===1));
});
