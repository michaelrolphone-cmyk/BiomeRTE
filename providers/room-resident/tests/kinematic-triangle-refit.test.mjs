import test from 'node:test';import assert from 'node:assert/strict';import {Vector3} from 'three';import {PRESETS} from '../web/textile_presets.js';
import {kinematicSurfaceContacts,exportContactOrder,kinematicTriangleQuery} from '../web/textile_contact.js';
import {authoredPiece} from '../web/wardrobe_textiles.js';
import {constraints} from '../web/textile_physics.js';
const V=(...v)=>new Vector3(...v);
function body(fixed){
 const p=[],faces=[],n=16;
 for(let z=0;z<=n;z++)for(let x=0;x<=n;x++)p.push(V((x-n/2)*.009,0,(z-n/2)*.009));
 for(let z=0;z<n;z++)for(let x=0;x<n;x++){const a=z*(n+1)+x,b=a+1,c=a+n+1,d=c+1;faces.push([a,c,b],[b,c,d]);}
 return {id:'skin',p,prev:p.map(p=>p.clone()),faces,material:PRESETS.wardrobe,kinematicSurface:true,fixedSweptGeometry:fixed,sweepRevision:{},exteriorContactNormal:()=>V(0,1,0)};
}
function fabric(){
 const material=PRESETS.cotton,p=[V(-.02,material.thickness*.35,-.02),V(.02,material.thickness*.35,-.02),V(0,material.thickness*.35,.02)];
 return authoredPiece('cloth',material,p,{faces:[[0,1,2]],uv:[[0,0],[.04,0],[.02,.04]]}).m;
}
function move(b,step){
 b.prev.forEach((v,i)=>v.copy(b.p[i]));
 b.p.forEach((v,i)=>{v.y=.0001*step+Math.sin(i*.13)*.00002*step;});
 b.sweepRevision={};
}
function read(m,b,vertexOnly){
 const vel=new Map(),r=kinematicSurfaceContacts([m],constraints,b,1/240,{vertexOnly,velocityContacts:vel});
 return {p:m.p.map(v=>v.toArray()),prev:m.prev.map(v=>v.toArray()),impulse:r.normalImpulseNs,work:r.workBoundJ,
  touches:r.witnesses.length,velocity:[...(vel.get(m)??[])].map(([i,vs])=>[i,vs.map(v=>[v.impulseNs,v.normal.toArray(),v.bodyTravel.toArray()])])};
}
test('fixed skin triangle-only sweeps match full-refit contact and preserve both exact leaf orders',()=>{
 const a=body(false),b=body(true),ma=fabric(),mb=fabric();
 const init=read(ma,a,true);assert.deepEqual(init,read(mb,b,true));let measuredImpulse=Math.abs(init.impulse);const order=exportContactOrder(b);
 assert.ok(order.triangles?.length&&order.edges?.length);
 for(let i=1;i<=4;i++){
   move(a,i);move(b,i);const r=read(ma,a,true);assert.deepEqual(r,read(mb,b,true));measuredImpulse+=Math.abs(r.impulse);
   assert.deepEqual(exportContactOrder(b),order);
 }
 // A later general non-fixed query must refresh its complete edge
 // hierarchy before use, not reuse the earlier triangle-only certificate.
 // Same fixed owner switches from triangles to full contact at the same
 // sweep revision, so stale edge bounds must never survive.
 assert.deepEqual(read(ma,a,false),read(mb,b,false));
 move(a,5);move(b,5);assert.deepEqual(read(ma,a,true),read(mb,b,true));
 assert.deepEqual(read(ma,a,false),read(mb,b,false));
 b.fixedSweptGeometry=false;move(a,6);move(b,6);
 assert.deepEqual(read(ma,a,false),read(mb,b,false));
 assert.deepEqual(exportContactOrder(b),order);assert.ok(measuredImpulse>0,'actual contact impulse required');
});
