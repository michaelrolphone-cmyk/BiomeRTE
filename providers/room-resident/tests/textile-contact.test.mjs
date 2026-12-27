import {test} from 'node:test';
import assert from 'node:assert/strict';
import {Vector3} from 'three';
import {COLS, Sheet, H, initialSheet, capsule, garmentSurface, collisionShapes, interpolateCapsules} from '../web/room_fabric.js';
import {softContacts,projectCapsules} from '../web/textile_contact.js';
import {PRESETS} from '../web/textile_presets.js';
const V=(...a)=>new Vector3(...a);
const near=(actual,expected,tol=1e-8)=>assert.ok(Math.abs(actual-expected)<=tol,actual+' vs '+expected);
const fabric={...PRESETS.cotton,thickness:.002};
function mesh(id,xyz,faces=[],inv=1){
 const p=xyz.map(a=>V(...a));
 return {id,material:fabric,p,prev:p.map(a=>a.clone()),faces,inv:p.map(()=>inv),contacts:{}};
}
const state=m=>m;
const plane=()=>mesh('fixed',[[-.4,0,-.4],[.4,0,-.4],[0,0,.8]],[[0,1,2]],0);
test('swept vertex vs moving face across 400 mm, and a near miss across the same bounds',()=>{
 const face=plane(),sample=mesh('point',[[0,.1,0],[.29,.1,.50]]);
 for(const p of face.p)p.y+=.20;
 for(const p of sample.p)p.y-=.20;
 const result=softContacts([sample,face],state,H);
 assert.equal(result.vertexFace,1);assert.equal(result.uncertain,0);
 near(sample.p[0].y,.202);near(sample.p[1].y,-.1);
 near(result.normalImpulseNs,.302/H);
 assert.deepEqual(sample.contacts,{fixed:true});
});
test('continuous edge-edge response balances unequal masses, including non-adjacent folds',()=>{
 // Edges cross at the middle. Every endpoint stays outside both features.
 for(const self of [false,true]){
   const top=[[-.14,.08,0],[.14,.08,0]],bottom=[[0,0,-.14],[0,0,.14]];
   const a=mesh('a',self?[...top,...bottom]:top),b=self?a:mesh('b',bottom);
   const j=self?2:0;
   b.inv[j]=b.inv[j+1]=.5;
   a.edges=[{a:0,b:1}];if(!self)b.edges=[];
   b.edges.push({a:j,b:j+1});
   a.p[0].y=a.p[1].y=-.08;
   const hit=softContacts(self?[a]:[a,b],state,H);
   assert.equal(hit.edgeEdge,1);assert.equal(hit.vertexFace,0);
   near(a.p[0].y-b.p[j].y,.002);
   near(a.p[0].y+a.p[1].y+2*(b.p[j].y+b.p[j+1].y),-.16);
   assert.ok(hit.normalImpulseNs>0);
 }
});
test('static traction, sliding and free separation obey a local Coulomb bound',()=>{
 const run=(dx,y)=>{
   const cloth=mesh('moving',[[0,.002,0]]);
   cloth.p[0].set(dx,y,0);
   const report=softContacts([cloth,plane()],state,H);
   return [cloth.p[0].x,report.normalImpulseNs];
 };
 const depth=.001;
 near(run(.0001,.001)[0],0);
 near(run(.005,.001)[0],.005-depth*fabric.response.kineticFriction);
 const [x,J]=run(.005,.009);near(x,.005);near(J,0);
});
test('thin sphere between quilt nodes supports material at an actual triangle interior and edge',()=>{
 for(const side of ['edge','face']){
   const k=8*COLS+8,r=initialSheet(),ids=side==='edge'?[k,k+1]:[k,k+1,k+COLS];
   const at=p=>ids.reduce((q,i)=>q.addScaledVector(p[i],1/ids.length),V());
   const centre=at(r);centre.y-=.032;
   const radius=.020,shape=capsule('sphere',centre,centre,radius);
   const s=new Sheet(),reference=new Sheet();
   let min=Infinity;
   for(let i=0;i<5;i++){
     s.step([shape]);reference.step([]);
     min=Math.min(min,at(s.p).distanceTo(centre)-radius);
     if(i===2){
       assert.ok(at(reference.p).distanceTo(centre)-radius<-.015);
       assert.ok(s.contacts.sphere?.size>=2);assert.ok(!s.contacts.quilt);
     }
   }
   console.log('quilt support',side,'minimum midpoint clearance mm',min*1000);
   assert.ok(min>=s.material.thickness*.5-2e-4);
 }
});
test('fast moving arm crosses stationary cloth and sweeps just once across fixed substeps',()=>{
 const previous={ForearmL:[-.4,-.12,0],HandL:[.4,-.12,0]},after={ForearmL:[-.4,.12,0],HandL:[.4,.12,0]};
 const shapes=collisionShapes({}, {}, after, null,previous);
 for(const steps of [1,2,4]){
   const m=mesh('panel',[[-.20,0,-.2],[.20,0,-.2],[0,0,.2]],[[0,1,2]]);
   for(let i=0;i<steps;i++){
     const [part]=interpolateCapsules(shapes,i/steps,(i+1)/steps);
     near(part.segment.a.y-part.segment.oldA.y,.24/steps);
     m.prev=m.p.map(p=>p.clone());
     for(let j=0;j<4;j++)projectCapsules(m,[part],m.inv,H/steps);
   }
   assert.ok(m.contacts.resident);
   // Test the axis crossing at the middle of each sloped edge.
   for(const i of [0,1])assert.ok((m.p[2].y+m.p[i].y)/2>=.1649);
 }
});

test('quilt with a metric cutting pattern uses the common shell and reference mass',()=>{
 const uv=initialSheet().map((_,i)=>[(i%COLS)*.08,(i/COLS|0)*.07]);
 const s=new Sheet(uv.map(([x,z])=>V(x,1,z)),null,PRESETS.quilt,uv);
 const [width,length]=uv.at(-1);
 near(s.shell.inv.reduce((mass,i)=>mass+1/i,0),width*length*PRESETS.quilt.density);
 s.step([]);
 near(s.tension,0);near(s.p[17].y,1-9.81*H*H);
 s.p[3].x+=.005;
 for(let k=0;k<20;k++)s.step([]);
 assert.ok(Number.isFinite(s.tension)&&s.tension<.01);
});

test('refining a flat, thick swatch below a diagonal thickness creates no internal pressure',async()=>{
 const {panel}=await import('../web/textile_mesh.js');
 const {makeShell}=await import('../web/textile_shell.js');
 for(const pitch of [.0012,.0006]){
   const m=panel({id:'p',width:pitch*9,length:pitch*13,pitch:pitch*(1+1e-9),center:[0,1,0],
     material:{...PRESETS.cotton,thickness:.001162}});
   const shell=makeShell(m);
   const report=softContacts([m],()=>shell,1/360);
   near(report.maxCorrectionM,0);
   assert.equal(report.edgeEdge+report.vertexFace,0);
 }
});

test('quilt rest requires support, negligible speed and negligible accumulated drift',()=>{
 const sheet=new Sheet(),start=sheet.p.map(p=>p.clone());
 assert.equal(sheet.quiet(start),false);
 sheet.touch(0,'floor');
 assert.equal(sheet.quiet(start),true);
 sheet.p[10].x+=.0004;
 assert.equal(sheet.quiet(start),false);
 sheet.prev[10].copy(sheet.p[10]);
 assert.equal(sheet.quiet(start),false);
 sheet.p[10].copy(start[10]);sheet.prev[10].copy(start[10]);
 sheet.grab([.5,.5],sheet.at([.5,.5]));
 assert.equal(sheet.quiet(start),false);
});

test('coincident fold can recover without forcing two fresh cut lips apart',()=>{
 const m=mesh('a',[[0,0,0],[-.1,0,-.1],[.1,0,-.1],[0,0,.2]],[[1,2,3]]);
 m.uv=[[.5,.5],[-.1,-.1],[.1,-.1],[0,.2]];
 assert.equal(softContacts([m],state,H).vertexFace,1);
 m.uv[0]=[0,0];m.p[0].copy(m.prev[0]);m.p.forEach((p,i)=>p.copy(m.prev[i]));
 assert.equal(softContacts([m],state,H).vertexFace,0);
});

test('sampled clothing lookup terminates for invalid trials and keeps ordinary support',()=>{
 const surface=garmentSurface(add=>add(0,.1,0));
 for(const x of [2**55,-(2**55),Infinity,NaN]){
   for(const bad of [V(x,0,0),V(0,0,x)]){
     const before=bad.toArray();
     assert.equal(surface.project(bad,V(0,.11,0)),false);
     assert.deepEqual(bad.toArray(),before);
   }
 }
 const good=V(.001,.10,-.001);
 assert.equal(surface.project(good,V(0,.11,0)),true);
 assert.ok(good.y>.106&&good.y<.107);
});
