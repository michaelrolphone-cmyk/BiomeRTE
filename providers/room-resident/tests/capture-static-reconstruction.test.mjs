import test from 'node:test';
import assert from 'node:assert/strict';
import {Vector3} from 'three';
import {assemblePattern} from '../web/sewn-pattern.js';
import {PRESETS} from '../web/textile_presets.js';
import {constraints} from '../web/textile_physics.js';
import {kinematicSurfaceContacts} from '../web/textile_contact.js';
import {box} from '../web/room_fabric.js';
import {surfaceTriangles} from '../web/pattern-sections.js';
import {reconstructCaptureClearance} from '../web/capture_material.js';
function fixture(){
 const z=(PRESETS.cotton.thickness+PRESETS.wardrobe.thickness)/2-.00004;
 const draft={panels:[{id:'panel',p:[[0,1,z],[.01,1,z],[0,1.01,z]],faces:[[0,1,2]],uv:[[0,0],[.01,0],[0,.01]],material:'cotton'}],seams:[]};
 const m=assemblePattern(draft,'cloth',PRESETS.cotton);m.stepSeconds=1/240;
 for(let i=0;i<m.p.length;i++)m.prev[i].copy(m.p[i]).add(new Vector3(-.00001,0,0));
 const skin={id:'skin',kinematicSurface:true,fixedSweptGeometry:true,sweepRevision:{},p:[new Vector3(-1,0,-1),new Vector3(1,0,-1),new Vector3(0,3,-1)],faces:[[0,1,2]],material:PRESETS.wardrobe};skin.prev=skin.p;
 const support=box('rigid',[0,1,-.05],[1,1,.1]),depth=.00004;
 for(let i=0;i<m.p.length;i++){m.p[i].z=support.bounds.max.z-depth;m.prev[i].z=m.p[i].z;}
 const depths=m.p.map(v=>{const q=v.clone();return support.project(q,v)?q.distanceTo(v):0;});
 const initial={body:0,self:0,between:0,uncertain:0,violations:depths.filter(x=>x>1e-8).length,maximumM:Math.max(...depths,0)};
 return {m,skin,initial,support};
}
test('zero-time thickness reconstruction retains velocity and accounts for stored energy',()=>{
 const {m,skin,initial,support}=fixture();assert.ok(initial.violations>0);
 const before=m.p.map((p,i)=>p.clone().sub(m.prev[i]));
 const report=reconstructCaptureClearance([m],skin,surfaceTriangles(skin),[support],[],[],m.stepSeconds,initial);
 assert.equal(report.status,'resolved',JSON.stringify(report));
 assert.equal(report.physicalSeconds,0);assert.equal(report.contact.violations,0);
 assert.ok(report.velocityErrorMps<1e-10);assert.ok(report.displacementM>0);
 assert.ok(report.components.every(r=>r.deltaJ<=r.toleranceJ));
 assert.ok(m.p.every((p,i)=>p.clone().sub(m.prev[i]).distanceTo(before[i])<1e-12));
});
test('actual crossed geometry cannot be manufactured into a static success',()=>{
 const {m,skin,initial,support}=fixture(),before=JSON.stringify([m.p,m.prev]);
 const report=reconstructCaptureClearance([m],skin,surfaceTriangles(skin),[support],[],[],m.stepSeconds,{...initial,body:1});
 assert.equal(report.status,'unresolved');assert.equal(JSON.stringify([m.p,m.prev]),before);
});
test('zero-time exposure cannot silently relocate a retained material grip',()=>{
 const {m,skin,initial,support}=fixture();
 const handle={id:m.id,binding:{f:[0],w:[1]},goal:m.p[0].clone(),stiffnessNPerM:1,capacityN:.1};
 const report=reconstructCaptureClearance([m],skin,surfaceTriangles(skin),[support],[],[handle],m.stepSeconds,initial);
 assert.equal(report.status,'resolved',JSON.stringify(report));
 assert.equal(report.contact.violations,0);
 assert.equal(report.staticAttachments.checked,false);
 assert.ok(report.staticAttachments.attachmentDisplacementM>1e-8);
});
