import {test} from 'node:test';
import assert from 'node:assert/strict';
import {Vector3} from 'three';
import {PRESETS} from '../web/textile_presets.js';
import {kinematicSurfaceContacts} from '../web/textile_contact.js';
import {boundContactGradient,solveBoundContactRows} from '../web/textile_bound_contact.js';
import {authoredPiece} from '../web/wardrobe_textiles.js';
const V=(...a)=>new Vector3(...a);
test('a virtual dense material point has the exact signed tangent plus normal derivative',()=>{
 const row={f:[0,1,2],weights:[.4,.3,.3],detail:[.12,-.1,.005]};
 const recipe={dense:{leg:[{first:0,count:1}],bound:[{bindings:new Map([[0,row]])}]}};
 const p=[V(.01,.3,.02),V(.04,.31,.022),V(.009,.33,.021)],direction=V(.8,.1,.6).normalize();
 const evaluate=()=>{
   const e=p[1].clone().sub(p[0]),q=p[2].clone().sub(p[0]);
   return p[0].clone().multiplyScalar(row.weights[0]).addScaledVector(p[1],row.weights[1]).addScaledVector(p[2],row.weights[2]).addScaledVector(e,row.detail[0]).addScaledVector(q,row.detail[1]).addScaledVector(e.clone().cross(q).normalize(),row.detail[2]).dot(direction);
 };
 const a=boundContactGradient(recipe,{},0,p,direction),h=1e-7;
 for(let i=0;i<3;i++)for(const k of ['x','y','z']){p[i][k]+=h;const plus=evaluate();p[i][k]-=2*h;const minus=evaluate();p[i][k]+=h;assert.ok(Math.abs(a.get(i)[k]-(plus-minus)/(2*h))<1e-7);}
});
test('kinematic witness collection preserves both geometries, and body has zero inverse mass',()=>{
 const cloth={id:'cloth',p:[V(0,-.1,0)],prev:[V(0,.1,0)],faces:[],material:PRESETS.cotton},body={id:'body',p:[V(-.4,0,-.4),V(.4,0,-.4),V(0,0,.8)],faces:[[0,1,2]],material:PRESETS.cotton,kinematicSurface:true,fixedSweptGeometry:true};
 body.prev=body.p.map(p=>p.clone());const before=body.p.map(p=>p.clone());
 const inv=()=>({inv:[1]});
 const a=kinematicSurfaceContacts([cloth],inv,body,1/45,{collectOnly:true}),b=kinematicSurfaceContacts([cloth],inv,body,1/45,{collectOnly:true});
 assert.equal(a.witnesses.length,1);assert.equal(b.witnesses.length,1);assert.equal(cloth.p[0].y,-.1);
 kinematicSurfaceContacts([cloth],inv,body,1/45);
 assert.ok(cloth.p[0].y>0);assert.deepEqual(body.p,before);
});
test('dense witness response moves physical shell degrees of freedom only',()=>{
 const p=[V(0,1,0),V(.02,1,0),V(0,1,.02)];
 const m=authoredPiece('panel',PRESETS.cotton,p,{faces:[[0,1,2]],uv:[[0,0],[1,0],[0,1]]}).m;
 const before=m.p.map(p=>p.clone()),g=new Map([[0,V(0,1,0)],[1,V(0,1,0)]]);
 const r=solveBoundContactRows(m,[{gradient:g,depth:.002}]);
 assert.ok(r.corrected>0);assert.ok(Math.abs(m.p[0].y+m.p[1].y-before[0].y-before[1].y-.002)<1e-9);
 assert.deepEqual(m.p[2],before[2]);
});
test('actual posed body topology reuse refits every changed sweep endpoint and preserves CCD witnesses',async()=>{
 const {posedBodySurface}=await import('../web/textile_kinematic_surface.js');
 const B=new Float64Array(36),xyz=[[-.4,0,-.4],[.4,0,-.4],[0,0,.8]];
 for(let i=0;i<3;i++)xyz[i].map(v=>v/.0024).forEach((v,j)=>B[i*12+j]=v);
 const it={id:'skin',o:{visible:true,geometry:{index:{array:new Uint16Array([0,1,2])}}}},sim={fabric:{B,base:new Map([[it,3]])}};
 const body=posedBodySurface(sim,[],PRESETS.cotton),prior=body.source;
 const cloth={id:'cloth',p:[V(0,.08,0)],prev:[V(0,.1,0)],faces:[],material:PRESETS.cotton};
 const inv=()=>({inv:[1]}),none=kinematicSurfaceContacts([cloth],inv,body,1/45,{collectOnly:true});assert.equal(none.witnesses.length,0);
 for(let i=0;i<3;i++)B[i*12+1]=.2/.0024;
 const reused=posedBodySurface(sim,[],PRESETS.cotton,prior,body),fresh=posedBodySurface(sim,[],PRESETS.cotton,prior);
 assert.equal(reused,body);assert.deepEqual(reused.p,fresh.p);assert.deepEqual(reused.prev,fresh.prev);
 const a=kinematicSurfaceContacts([cloth],inv,reused,1/45,{collectOnly:true}).witnesses,b=kinematicSurfaceContacts([cloth],inv,fresh,1/45,{collectOnly:true}).witnesses;
 assert.equal(a.length,1);assert.equal(b.length,1);assert.equal(a[0].depth,b[0].depth);assert.equal(a[0].toi,b[0].toi);assert.deepEqual(a[0].normal,b[0].normal);
 it.o.geometry.index.array=new Uint16Array([0,2,1]);assert.notEqual(posedBodySurface(sim,[],PRESETS.cotton,reused.source,reused),reused);
});
test('additional physical contact participates in actual adaptive acceptance and rollback',async()=>{
 const {stepCloth,constraints}=await import('../web/textile_physics.js');
 const p=[V(0,1,0),V(.02,1,0),V(0,1,.02)];
 const panel=()=>authoredPiece('panel',PRESETS.cotton,p,{faces:[[0,1,2]],uv:[[0,0],[1,0],[0,1]]}).m;
 const a=panel(),b=panel(),seen=[];
 const trace=[];
 const run=(m,work)=>stepCloth([m],[],[],[],{dt:1/45,gravity:0,passes:1,adaptive:true,trace:t=>trace.push(t),physicalContact:(meshes,h,from,to)=>{
   seen.push([from,to,h]);const c=constraints(meshes[0]),v=meshes[0].p[0];const previous=v.x;
   v.x+=.001; // known nonzero membrane strain after physical callback
   return work?1000:0;
 }});
 const good=run(a,true);assert.ok(good.checked);assert.equal(good.unresolvedJ,0);assert.equal(seen.length,1);assert.ok(a.p[0].x>0);
 seen.length=0;trace.length=0;
 try{const bad=run(b,false);assert.ok(bad.unresolvedJ>0||bad.retries>0||bad.iterationRetries>0);}catch(e){assert.match(e.message,/Unresolved cloth energy/);}
 assert.ok(seen.length>1);assert.ok(trace.some(t=>t.gain>0));
});
test('a moving kinematic support supplies measured positive impulse work, a stationary one supplies none',()=>{
 const run=dy=>{
   const p=[V(-.4,0,-.4),V(.4,0,-.4),V(0,0,.8)],body={id:'body',prev:p.map(v=>v.clone()),p,faces:[[0,1,2]],material:PRESETS.cotton,kinematicSurface:true};
   p.forEach(v=>v.y+=dy);
   const cloth={id:'cloth',p:[V(0,-.01,0)],prev:[V(0,.1,0)],faces:[],material:PRESETS.cotton};
   const h=1/45,report=kinematicSurfaceContacts([cloth],()=>({inv:[1]}),body,h);
   assert.ok(report.normalImpulseNs>0);return report;
 };
 assert.equal(run(0).workBoundJ,0);assert.ok(run(.05).workBoundJ>0);
});
test('a multi-panel dense witness resolves against actual mass and incident faces of each panel',async()=>{
 const {solveMaterialContactRows}=await import('../web/textile_bound_contact.js');
 const panel=(id,y)=>authoredPiece(id,PRESETS.cotton,[V(0,y,0),V(.02,y,0),V(0,y,.02)],{faces:[[0,1,2]],uv:[[0,0],[1,0],[0,1]]}).m;
 const a=panel('a',1),b=panel('b',1.1),g=new Map([[0,V(0,-1,0)],[3,V(0,1,0)]]);
 const result=solveMaterialContactRows([a,b],[{gradient:g,depth:.002}]);
 assert.ok(result.corrected>0);assert.ok(Math.abs(a.p[0].y-.999)<1e-10);assert.ok(Math.abs(b.p[0].y-1.101)<1e-10);
 assert.equal(a.p[1].y,1);assert.equal(b.p[1].y,1.1);
});
test('a static initial triangle crossing produces actual outward physical witnesses, not a fabricated sweep',async()=>{
 const {staticMaterialContactRows}=await import('../web/textile_static_contact.js');
 const body={p:[V(-.2,0,-.2),V(0,0,.2),V(.2,0,-.2)],faces:[[0,1,2]],sweepRevision:{},material:PRESETS.cotton,kinematicSurface:true};
 const m=authoredPiece('cloth',PRESETS.cotton,[V(-.04,-.01,0),V(.04,.01,0),V(0,.02,.04)],{faces:[[0,1,2]],uv:[[0,0],[1,0],[0,1]]}).m;
 // A planar single triangle has zero bounding volume; include a separate
 // actual nonintersecting triangle to define a genuine body surface box.
 body.p.push(V(.3,.3,.3),V(.4,.3,.3),V(.3,.3,.4));body.faces.push([3,4,5]);
 const surface={p:m.p,faces:m.faces,used:[0,1,2],gradient:(i,n)=>new Map([[i,n.clone()]])};
 const a=staticMaterialContactRows([surface],body,.0005);
 assert.equal(a.intersections,1);assert.ok(a.rows.length>0);
 for(const row of a.rows)assert.ok([...row.gradient.values()].every(v=>v.y>=0));
 const before=m.p.map(p=>p.clone());solveBoundContactRows(m,a.rows);
 assert.ok(m.p.some((p,i)=>p.y>before[i].y));assert.deepEqual(body.p[0],V(-.2,0,-.2));
});
test('coupled material contact is solved once inside each requested physical sweep, never again as a duplicate final correction',async()=>{
 const {stepCloth}=await import('../web/textile_physics.js');
 const m=authoredPiece('panel',PRESETS.cotton,[V(0,1,0),V(.02,1,0),V(0,1,.02)],{faces:[[0,1,2]],uv:[[0,0],[1,0],[0,1]]}).m,seen=[];
 const result=stepCloth([m],[],[],[],{dt:1/45,passes:3,adaptive:false,physicalContactEachSweep:true,physicalContact:(ms,h,from,to,stage)=>{seen.push(stage);return 0;}});
 assert.equal(result.maxAcceptedSweeps,3);
 assert.deepEqual(seen,[{pass:0,final:false},{pass:1,final:false},{pass:2,final:true}]);
 seen.length=0;stepCloth([m],[],[],[],{dt:1/45,passes:3,adaptive:false,physicalContact:(ms,h,from,to,stage)=>{seen.push(stage);return 0;}});
 assert.deepEqual(seen,[{pass:2,final:true}]);
});
test('actual kinematic body exterior determines contact side for initially overlapping material',async()=>{
 const {kinematicSurfaceContacts}=await import('../web/textile_contact.js');
 const {bindExteriorContact}=await import('../web/textile_kinematic_surface.js');
 const body={id:'body',p:[V(-.2,0,-.2),V(.2,0,-.2),V(0,0,.2)],faces:[[0,1,2]],sweepRevision:{},material:PRESETS.cotton,kinematicSurface:true};
 body.prev=body.p.map(p=>p.clone());bindExteriorContact(body,(_,n)=>n.y<0?n.negate():n,q=>q.y<0);
 const m=authoredPiece('cloth',PRESETS.cotton,[V(0,-.0001,0),V(.02,-.0001,0),V(0,-.0001,.02)],{faces:[[0,1,2]],uv:[[0,0],[1,0],[0,1]]}).m;
 m.prev=m.p.map(p=>p.clone());m.p.forEach(p=>p.y-=.002);
 const r=kinematicSurfaceContacts([m],()=>({inv:m.p.map(()=>1)}),body,1/45,{collectOnly:true});
 const witnesses=r.witnesses.filter(h=>h.a===m&&h.aIds.length===1&&h.b===body);
 assert.ok(witnesses.length>0);
 assert.ok(witnesses.every(h=>h.normal.y>.99&&h.depth>.002));
});
test('signed actual surface checks detect fully embedded cloth without treating raster clearance as penetration',async()=>{
 const {signedMaterialContactRows,staticMaterialContactRows}=await import('../web/textile_static_contact.js');
 const body={p:[V(-.2,0,-.2),V(0,0,.2),V(.2,0,-.2)],faces:[[0,1,2]],sweepRevision:{},material:PRESETS.cotton,kinematicSurface:true};
 const m=authoredPiece('cloth',PRESETS.cotton,[V(-.02,-.005,0),V(.02,-.005,0),V(0,-.005,.02),V(0,.005,0)],{faces:[[0,1,2]],uv:[[0,0],[1,0],[0,1],[.5,.5]]}).m;
 const surface={p:m.p,faces:m.faces,used:[0,1,2,3],gradient:(i,n)=>new Map([[i,n.clone()]])};
 assert.equal(staticMaterialContactRows([surface],body,.0005).intersections,0);
 const r=signedMaterialContactRows([surface],body,.0005,(_,n)=>n.y<0?n.negate():n,()=>.005);
 assert.equal(r.checked,4);assert.equal(r.inside,3);assert.equal(r.uncertain,0);
 assert.ok(r.rows.every(x=>x.depth>.005&&[...x.gradient.values()].every(v=>v.y>.99)));
 assert.ok(Math.abs(r.maxInsideM-.005)<1e-12);
});
test('unresolved physical contact cannot be accepted by energy descent alone',async()=>{
 const {stepCloth}=await import('../web/textile_physics.js');
 const dt=1/45,m=authoredPiece('panel',PRESETS.cotton,[V(0,1,0),V(.02,1,0),V(0,1,.02)],{faces:[[0,1,2]],uv:[[0,0],[1,0],[0,1]]}).m;
 const seen=[];
 const report=stepCloth([m],[],[],[],{dt,gravity:0,physicalContact:(ms,h,from,to,stage)=>{seen.push({h,from,to});return {workBoundJ:0,feasible:h<dt};}});
 assert.equal(report.substeps,2);assert.ok(report.retries>0);assert.equal(report.unresolvedJ,0);
 assert.ok(seen.some(x=>x.h===dt));assert.ok(seen.some(x=>x.h===dt/2));
});
test('awaited contact suspends exactly one physical trial and matches synchronous integration',async()=>{
 const {stepCloth,stepClothAsync}=await import('../web/textile_physics.js');
 const make=()=>authoredPiece('panel',PRESETS.cotton,[V(0,1,0),V(.02,1,0),V(0,1,.02)],{faces:[[0,1,2]],uv:[[0,0],[1,0],[0,1]]}).m;
 const a=make(),b=make(),seen=[];
 function* contact(ms,h,from,to,stage){
   const x=yield {matrix:[new Map([[0,2]])],rhs:[0]};
   assert.equal(x.solution[0],0);seen.push(stage.pass);return {workBoundJ:0,feasible:true};
 }
 const options={gravity:0,passes:3,physicalContactEachSweep:true,physicalContact:contact};
 const x=stepCloth([a],[],[],[],{...options,contactSolver:()=>({solution:[0]})});
 const y=await stepClothAsync([b],[],[],[],{...options,contactSolver:async()=>({solution:[0]})});
 assert.deepEqual(a.p,b.p);assert.deepEqual(x,y);assert.deepEqual(seen,[0,1,2,0,1,2]);
 const before=b.p.map(v=>v.clone()),previous=b.prev.map(v=>v.clone());
 await assert.rejects(stepClothAsync([b],[],[],[],{...options,contactSolver:async()=>{throw Error('neutral native interruption');}}),/neutral native interruption/);
 assert.deepEqual(b.p,before);assert.deepEqual(b.prev,previous);
});
test('preloaded exterior body contact preserves measured clearance without adding energy at rest',async()=>{
 const {kinematicSurfaceContacts}=await import('../web/textile_contact.js');
 const {bindExteriorContact}=await import('../web/textile_kinematic_surface.js');
 const body={id:'body',p:[V(-.2,0,-.2),V(.2,0,-.2),V(0,0,.2)],faces:[[0,1,2]],sweepRevision:{},material:PRESETS.cotton,kinematicSurface:true};
 body.prev=body.p.map(p=>p.clone());bindExteriorContact(body,(_,n)=>n.y<0?n.negate():n);
 const m={id:'cloth',p:[V(0,.0001,0)],prev:[V(0,.0001,0)],faces:[],material:PRESETS.cotton};
 const inv=()=>({inv:[1]});
 assert.equal(kinematicSurfaceContacts([m],inv,body,1/45,{collectOnly:true}).witnesses.length,0);
 m.p[0].y-=.00005;
 const r=kinematicSurfaceContacts([m],inv,body,1/45,{collectOnly:true});
 assert.ok(r.witnesses.length>0);assert.ok(Math.abs(r.witnesses[0].depth-.00005)<1e-10);
});
