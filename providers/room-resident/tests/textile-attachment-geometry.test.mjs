import {test} from 'node:test';
import assert from 'node:assert/strict';
import {Vector3} from 'three';
import {materialAttachmentPoint,materialAttachmentGradient} from '../web/textile_attachment_geometry.js';
import {authoredPiece} from '../web/wardrobe_textiles.js';
import {constraints,invalidate,binding} from '../web/textile_physics.js';
import {connectedMaterialMetric} from '../web/textile_global_step.js';
import {PRESETS} from '../web/textile_presets.js';
import {beginShell} from '../web/textile_shell.js';
const V=(...x)=>new Vector3(...x);
test('mixed authored dense attachment retains each tangent and normal detail with exact gradient',()=>{
 const p=[V(0,0,0),V(.03,.002,0),V(0,0,.02),V(.03,.001,.02)],samples=[{f:[0,1,2],weights:[.2,.3,.5],detail:[.07,-.02,.001],weight:.4},{f:[1,3,2],weights:[.3,.3,.4],detail:[-.02,.04,.0005],weight:.6}];
 const point={f:[0,1,2,3],w:[.08,.3,.44,.18],samples},dir=V(.2,-.7,.4);
 const g=materialAttachmentGradient(point,dir,p),h=1e-7;
 for(const [i,v] of g)for(let axis=0;axis<3;axis++){
   p[i].setComponent(axis,p[i].getComponent(axis)+h);const a=materialAttachmentPoint(point,p).dot(dir);
   p[i].setComponent(axis,p[i].getComponent(axis)-2*h);const b=materialAttachmentPoint(point,p).dot(dir);
   p[i].setComponent(axis,p[i].getComponent(axis)+h);
   assert.ok(Math.abs((a-b)/(2*h)-v.getComponent(axis))<1e-7);
 }
});
test('connected material metric differentiates exact normal-offset seam energy, not coarse proxy',()=>{
 const m=authoredPiece('material',PRESETS.cotton,[V(0,.1,0),V(.03,.1,0),V(0,.1,.03)],{faces:[[0,1,2]],uv:[[0,0],[1,0],[0,1]]}).m;
 m.integration={shell:'coupled-implicit'};invalidate(m);const s=constraints(m),dt=1/45;beginShell(s,dt);
 const a=binding([m],{id:'material',binding:{f:[0,1,2],w:[.2,.3,.5],samples:[{f:[0,1,2],weights:[.2,.3,.5],detail:[.02,-.04,.001],weight:1}]}});
 const h={goal:V(.02,.08,.03)},link={a,h},k=850;
 const no=connectedMaterialMetric([s],[],dt,()=>k),yes=connectedMaterialMetric([s],[link],dt,()=>k);
 const energy=()=>.5*k*dt*dt*materialAttachmentPoint(a).distanceToSquared(h.goal),epsilon=1e-7;
 for(let i=0;i<m.p.length;i++)for(let axis=0;axis<3;axis++){
   const q=m.p[i],j=3*i+axis;q.setComponent(axis,q.getComponent(axis)+epsilon);const x=energy();q.setComponent(axis,q.getComponent(axis)-2*epsilon);const y=energy();q.setComponent(axis,q.getComponent(axis)+epsilon);
   assert.ok(Math.abs((x-y)/(2*epsilon)-(yes.gradient[j]-no.gradient[j]))<1e-9);
 }
});
