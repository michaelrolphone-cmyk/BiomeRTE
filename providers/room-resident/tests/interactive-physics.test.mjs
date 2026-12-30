import test from 'node:test';import assert from 'node:assert/strict';
import {Sheet,saveDynamics} from '../web/room_fabric.js';
import {panel,V} from '../web/textile_mesh.js';
import {PRESETS} from '../web/textile_presets.js';
import {stepCloth,constraints} from '../web/textile_physics.js';
import {sceneSolver} from '../web/textile_view.js';
import {requestFullResolution,lodPolicy,wardrobePolicy} from '../web/physical_lod.js';
import {checkpointMesh,installCheckpointMesh,encodePhysicalValue,decodePhysicalValue} from '../web/host_checkpoint.js';
import {interactiveSkin,interactiveContactReceipt} from '../web/physical_lod.js';
import {kinematicSurfaceContacts,softContacts,projectCapsules} from '../web/textile_contact.js';
const policy={mode:'interactive',spacingM:.12,skinSpacingM:.035,passes:3},dt=1/45;
const make=()=>panel({id:'cloth-1',width:.24,length:.24,pitch:.02,center:[0,1,0],material:PRESETS.cotton,form:'bedding'});
test('interactive advances actual finite physical intervals with approximate endpoint proof, exact durable rest',()=>{
 const m=make(),start=m.p.map(v=>v.clone()),s=sceneSolver({physicalAttention:{policy}});
 for(let i=0;i<5;i++){const r=s([m],[],[],[],{dt});assert.equal(r.quality,'interactive-position');assert.equal(r.fullWorkChecked,false);assert.equal(r.approximation.endpoint.accepted,true);assert.equal(r.substeps,1);}
 assert(m.p.some((p,i)=>p.distanceTo(start[i])>0));assert(m.interactiveRest instanceof Float64Array);
 const row=decodePhysicalValue(JSON.parse(JSON.stringify(encodePhysicalValue(checkpointMesh(m))))),n=make();
 installCheckpointMesh(n,row);assert.deepEqual(n.interactiveRest,m.interactiveRest);assert.deepEqual(n.p,m.p);assert.deepEqual(n.prev,m.prev);
 const release=requestFullResolution(m);const r=s([m],[],[],[],{dt});release();assert.notEqual(r.quality,'interactive-position');
});
test('unchecked approximate candidate cannot publish or retain wrong endpoint',()=>{
 const m=make(),p=m.p.map(v=>v.clone()),prev=m.prev.map(v=>v.clone());
 assert.throws(()=>stepCloth([m],[],[],[],{interactive:true,passes:2,dt,interactiveEndpoint:()=>({accepted:false})}),/Interactive endpoint/);
 assert.deepEqual(m.p,p);assert.deepEqual(m.prev,prev);
});
test('coarse skin retains actual previous and current samples with dynamic source, full quality overrides',()=>{
 const p=[V(0,0,0),V(.01,0,0),V(.1,0,0),V(0,.1,0)],prev=p.map(q=>q.clone());
 const skin={id:'skin',p,prev,faces:[[0,2,3],[0,1,3],[1,2,3]],material:PRESETS.wardrobe};
 const a=interactiveSkin(skin,.035);assert(a.faces.length<skin.faces.length);
 p[0].z+=.01;const b=interactiveSkin(skin,.035);assert.equal(a,b);assert(b.p.some((v,i)=>v.distanceTo(b.prev[i])>0));
 assert.equal(wardrobePolicy({policy}).mode,'interactive');assert.equal(lodPolicy({policy:{...policy,mode:'full'}}).mode,'full');
});

test('actual quilt codec retains approximate rest with old exact checkpoints still readable',()=>{
 const sheet=new Sheet(),m=sheet.mesh,s=sceneSolver({physicalAttention:{policy}});
 s([m],[],[],[],{dt});const row=saveDynamics(m);
 assert(Array.isArray(row.interactiveRest));const copy=new Sheet(m.p.map(q=>q.clone()),m.prev.map(q=>q.clone()),PRESETS.quilt,null,row);
 assert.deepEqual(copy.mesh.interactiveRest,m.interactiveRest);
 const old={...row};delete old.interactiveRest;assert.equal(new Sheet(m.p.map(q=>q.clone()),m.prev.map(q=>q.clone()),PRESETS.quilt,null,old).mesh.interactiveRest,undefined);
});
