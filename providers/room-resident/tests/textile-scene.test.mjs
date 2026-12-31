import {test} from 'node:test';
import assert from 'node:assert/strict';
import {V,panel,pack,mass} from '../web/textile_mesh.js';
import {Workshop} from '../web/textile_shop.js';
import {PRESETS} from '../web/textile_presets.js';
import {coupleSurfaces,textileReading,stepCloth,constraints} from '../web/textile_physics.js';
import {sceneSolver} from '../web/textile_view.js';
import {box,capsule,H} from '../web/room_fabric.js';

const make=(id,y)=>panel({id,width:.06,length:.08,center:[0,y,0],material:PRESETS.jersey});
const store=pieces=>({epoch:'test',seq:0,serial:4,pieces,tools:[],seams:[],holds:{},events:[]});
const grip=(p,gap=.021)=>({thumb:[p.x,p.y-gap/2,p.z],index:[p.x,p.y+gap/2,p.z]});
const table=box('table',[0,-.025,0],[1,.05,1]);
test('a connected article can be fitted, released, reloaded and removed by a different sewn panel',()=>{
 const lower=make('cloth-1',.009),upper=make('cloth-2',.0097);
 upper.fit={anchoring:true,scale:1,width:1,length:1,depth:1.4};
 const shop=new Workshop(store([pack(lower),pack(upper)]));
 const initial=shop.meshes.reduce((s,m)=>s+mass(m),0);
 const needle={kind:'needle',id:'needle-3',p:[-.032,.0177,.02],yaw:0,thread:1};
 assert.ok(shop.act(needle,1,[]));
 assert.ok(shop.slice(V(-.1,.009,0),V(.1,.009,0),.002));
 assert.equal(shop.meshes.length,4);
 assert.equal(shop.seams.length,1);
 assert.ok(Math.abs(shop.meshes.reduce((s,m)=>s+mass(m),0)-initial)<1e-14);
 const {a,b}=shop.seams[0];
 const xyz=shop.point(a),pose={joints:{HandL:[0,.042,0]},pads:{right:grip(xyz)},yaw:0};
 function act(s,action,ref,gap){
   pose.pads.right=grip(s.point(ref),gap);
   const ok=s.step(pose,[table],{action,hand:'right',id:ref.id,uv:ref.uv,joint:'HandL'},1,action);assert.ok(ok,JSON.stringify(s.observation));
   assert.ok(s.observation.effect,JSON.stringify(s.observation.reading));
 }
 act(shop,'take_textile',a);
 act(shop,'wear_textile',a);
 assert.equal(shop.piece(a.id).anchor.joint,'HandL');
 act(shop,'release_textile',a,.033);
 assert.deepEqual(shop.holds,{});
 delete pose.pads.right;
 for(let j=0;j<8;j++){
   pose.joints.HandL[1]+=.003;
   assert.ok(shop.step(pose,[table],null,0,''));
 }
 assert.ok(shop.point(a).y-xyz.y>.018);
 assert.ok(shop.point(a).distanceTo(shop.point(b))<.002);
 const copy=new Workshop(JSON.parse(JSON.stringify(shop.snapshot())));
 assert.deepEqual(copy.assembly(b.id).map(m=>m.id).sort(),[a.id,b.id].sort());
 assert.deepEqual(copy.piece(a.id).anchor,shop.piece(a.id).anchor);
 act(copy,'take_textile',b);
 act(copy,'remove_textile',b);
 assert.ok(copy.meshes.every(m=>!m.anchor));
 assert.equal(copy.seams.length,1);
 assert.ok(copy.piece(a.id).article);
});
test('owner sizing is present on the first solve even when supplied before tessellation',()=>{
 const fit={width:1.1,length:1.5,depth:1.2,scale:.9,anchoring:false};
 const shop=new Workshop(store([{id:'cloth-1',width:.2,length:.1,center:[0,.1,0],fit,material:PRESETS.knit}]));
 assert.deepEqual(shop.piece('cloth-1').fit,fit);
 const shell=constraints(shop.piece('cloth-1'));
 assert.ok(Math.abs(shell.tris.reduce((s,t)=>s+t.A,0)-.02*1.1*1.5*.9**2)<1e-12);
});
test('swept cross-clock layer collision acts on both meshes and does not repeat self contact',()=>{
 const a=make('cloth-2',.08),b=make('wardrobe/test',.09);
 for(const p of a.prev)p.y=.1;
 for(const m of [a,b]){m.contactNodes={};m.contacts={};}
 const sum=()=>[a,b].flatMap(m=>m.p.map((p,i)=>p.y/constraints(m).inv[i])).reduce((s,x)=>s+x,0);
 const before=sum(),report=coupleSurfaces([a],[b]);
 assert.ok(report.vertexFace+report.edgeEdge>0);
 assert.ok(Math.abs(before-sum())<1e-13);
 assert.ok(b.p.some(p=>p.y<.09)&&a.p.some(p=>p.y>.08));
 assert.ok(a.contactNodes[b.id].size&&b.contactNodes[a.id].size);
 assert.ok(Number.isFinite(report.energyChangeJ));
 assert.equal(coupleSurfaces([a],[make('far',1)]),undefined);
});
test('quilt and workshop share one clock, grip interpolation, CCD and measurements',()=>{
 const quilt=make('quilt',.091),panel=make('cloth-3',.09);
 quilt.contactNodes={};panel.contactNodes={};
 const solve=sceneSolver({});
 const touch=capsule('finger',V(-.015,.087,-.02),V(-.015,.087,-.02),.004);
 const hold={id:'quilt',binding:{f:[0,1,3,4],w:[.25,.25,.25,.25]},goal:V(-.015,.091,-.02)};
 const r=solve([quilt,panel],[touch],[],[hold],{dt:H,preferIterations:true});
 assert.ok(r.checked&&Number.isFinite(hold.slipM));
 const v=textileReading(quilt);
 assert.equal(v.nodes,quilt.p.length);
 assert.ok(v.contacts.includes('finger'),JSON.stringify(v));
 assert.ok(quilt.contactNodes.finger.size);
 assert.ok(v.peakStrain.every(Number.isFinite));
 assert.ok(Math.abs(mass(quilt)-v.massKg)<1e-12);
 assert.throws(()=>stepCloth([quilt],[],[],[{...hold,binding:{f:[-1],w:[1]}}]),/binding/);
});
test('coupling detects a complete crossing even if the final interval has zero velocity',()=>{
 const a=make('cloth-3',.12),b=make('wardrobe/top',.10);
 stepCloth([a],[],[],[],{gravity:0});
 // Simulate an impact and rest at the end of this frame. Both velocity
 // endpoints lie below the other layer. The frame began above it.
 for(const p of [...a.p,...a.prev])p.y=.08;
 a.stepSeconds=H/32;
 const r=coupleSurfaces([a],[b]);
 assert.ok(r?.vertexFace>0);
 assert.ok(a.p[4].y>b.p[4].y);
 assert.ok(Math.abs((a.p[4].y-a.prev[4].y)*32-(a.p[4].y-.08))<1e-12);
});
test('a rejected rig step cannot give the other clock an unbalanced impulse or report fresh touch',()=>{
 const a=make('cloth-1',.08),b=make('wardrobe/top',.08);
 b.rejection={reason:'Unresolved cloth energy',gain:.07,retries:7};
 b.contacts={finger:true};
 const reading=textileReading(b);
 assert.equal(reading.accepted,false);
 assert.deepEqual(reading.contacts,[]);
 assert.equal(reading.rejection.gain,.07);
 const at=a.p.map(v=>v.clone());
 const solve=sceneSolver({textileSurfaces:()=>({meshes:[b],commit:()=>assert.fail('stale reaction')})});
 assert.equal(solve([a],[],[],[],{gravity:0}).rigContact.accepted,false);
 assert.ok(a.p.every((p,i)=>p.distanceTo(at[i])<1e-10));
});
test('an adaptive grip traverses the measured pad path once, including its work and slip limit',()=>{
 const a=make('a',.16),b=make('b',.16),start=a.p[4].clone(),end=start.clone().add(V(.004,.006,0));
 const handle={id:a.id,binding:{f:[4],w:[1]},origin:start,goal:end,capacityN:.8};
 a.refinement=2;a.refinementPhase=1;
 const first=stepCloth([a],[],[],[handle],{gravity:0});
 let total=0,steps=0;
 for(let i=0;i<4;i++){
   const h={...handle,id:b.id,origin:start.clone().lerp(end,i/4),goal:start.clone().lerp(end,(i+1)/4)};
   b.refinement=0;
   const r=stepCloth([b],[],[],[h],{dt:H/4,gravity:0});
   total+=r.workBoundJ;steps+=r.substeps;
 }
 assert.ok(total>0&&Math.abs(first.workBoundJ-total)<1e-13);
 assert.equal(first.substeps,steps);
 for(let i=0;i<a.p.length;i++)assert.ok(a.p[i].distanceTo(b.p[i])<1e-12);
 assert.ok(handle.forceEstimateN<=handle.capacityN+1e-12);
 assert.ok(Math.abs(handle.slipM-end.distanceTo(a.p[4]))<1e-12);
});
test('a stale refinement can be retried from the same state without accepting the impact energy',()=>{
 const a=make('a',.0096),b=make('b',.0096);
 const plane={id:'support',project(p){if(p.y>=.01)return false;p.y=.01;return true;}};
 a.refinement=6;a.refinementPhase=1;
 a.stepSeconds=b.stepSeconds=H/64;
 // A stationary panel initially inside this support would have to gain
 // m g (0.4 mm) with zero work. No timestep can legitimately accept it.
 const stationary=make('stationary',.0096);
 const held=pack(stationary);
 assert.throws(()=>stepCloth([stationary],[plane],[],[]),e=>e.detail?.gain>e.detail?.workToleranceJ);
 assert.deepEqual(pack(stationary).p,held.p);
 // Supply actual incoming kinetic energy. A stale tiny dt still makes
 // that same displacement too expensive, while an outer step can close it.
 for(const m of [a,b])for(const p of m.prev)p.y+=.15*m.stepSeconds;
 const result=stepCloth([a],[plane],[],[]);
 const direct=stepCloth([b],[plane],[],[]);
 assert.equal(result.restartedFrom.depth,6);
 assert.ok(result.restartedFrom.gain>100*result.unresolvedJ);
 assert.equal(result.unresolvedJ,direct.unresolvedJ);
 assert.deepEqual(a.p,b.p);
 assert.deepEqual(a.prev,b.prev);
 assert.ok(a.contactNodes?.support||a.contacts.support);
 // Persistent excess work still rejects atomically, including on retry.
 const c=make('c',.0096),snapshot=pack(c);
 c.refinement=6;c.refinementPhase=1;
 const invalid={id:'bad',project(p){p.y+=.2;return true;}};
 assert.throws(()=>stepCloth([c],[invalid],[],[]),err=>err.message==='Unresolved cloth energy'&&err.detail.retryGain>0);
 assert.deepEqual(pack(c).p,snapshot.p);
 assert.deepEqual(pack(c).prev,snapshot.prev);
 assert.equal(c.refinement,6);
});
