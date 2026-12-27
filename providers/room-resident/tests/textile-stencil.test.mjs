import test from 'node:test';
import assert from 'node:assert/strict';
import {panel,V} from '../web/textile_mesh.js';
import {constraints,placementSeams} from '../web/textile_physics.js';
import {materialAttachmentGradient,materialAttachmentPoint} from '../web/textile_attachment_geometry.js';
import {PRESETS} from '../web/textile_presets.js';

// Direct material gradients serve as oracle, including last-weight Map
// semantics on repeated sites and moving detail on the second endpoint.
for(const detail of [false,true])test('sewn stencil stays exact as directions change, detail='+detail,()=>{
 const make=()=>panel({id:'patch',material:PRESETS.jersey,width:.1,length:.12,pitch:.04,center:[0,.3,0]});
 const a={id:'patch',binding:{f:[0,1,1,2],w:[.25,.25,.125,.375]}};
 const b={id:'patch',binding:{f:[1,4,5],w:[.2,.3,.5]}};
 if(detail)b.binding.samples=[{f:b.binding.f,weights:b.binding.w,weight:1,detail:[.03,-.05,.001]}];
 const m=make(),ref=make(),solver=placementSeams([m],[{a,b,slack:.004}]);
 const x={m:ref,...a.binding},y={m:ref,...b.binding},inv=constraints(ref).inv;
 let lambda=0;
 for(let i=0;i<24;i++){
   if(i%6===0){lambda=0;solver.reset();}
   for(const s of [ref,m])s.p[4].y+=Math.sin(i)*.002;
   const dt=1/(45*(i%2+1));
   const n=materialAttachmentPoint(y).sub(materialAttachmentPoint(x)),len=n.length();
   n.divideScalar(len);
   const compliance=q=>{
     let sum=0;
     for(const [k,g] of materialAttachmentGradient(q,n))sum+=g.lengthSq()*inv[k];
     return sum;
   };
   const alpha=1/(dt*dt*850),dl=(len-.004-alpha*lambda)/(compliance(x)+compliance(y)+alpha);
   const next=Math.max(0,lambda+dl),delta=next-lambda;
   for(const [q,scale] of [[x,delta],[y,-delta]])
     for(const [k,g] of materialAttachmentGradient(q,n))ref.p[k].addScaledVector(g,scale*inv[k]);
   lambda=next;
   solver.solve(dt);
   assert.deepEqual(m.p,ref.p);
 }
});
