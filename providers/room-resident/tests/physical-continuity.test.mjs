import {test} from 'node:test';
import assert from 'node:assert/strict';
import {Group,Matrix4} from 'three';
import {H,Sheet,poseStamp,sweepBreak,quiltController,initialSheet,padReading,pinchDepth,box,armBarrier,fastenerContact} from '../web/room_fabric.js';
import {V,panel,pack} from '../web/textile_mesh.js';
import {Workshop} from '../web/textile_shop.js';
import {textileController} from '../web/textile_view.js';
import {stepCloth,constraints,coupleSurfaces} from '../web/textile_physics.js';
import {PRESETS} from '../web/textile_presets.js';
import {worldSurfaces,handContact} from '../web/wardrobe_textiles.js';

const uv=[.5,.5],centre=initialSheet()[161];
const pads=(p,d=.021,radiusM=.016)=>({right:{radiusM,
 thumb:[p.x-d/2,p.y,p.z],index:[p.x+d/2,p.y,p.z]}});
const stock=(pieces=[],tools=[])=>({epoch:'stock',seq:0,serial:5,pieces:pieces.map(pack),tools,holds:{},seams:[],events:[]});
const patch=(id,x,y=.5)=>panel({id,width:.12,length:.12,center:[x,y,0],material:PRESETS.jersey});
const make=()=>{
 const pivot=new Group(),catalog={quilt:{center:[0,0,0]}};
 return quiltController(pivot,catalog,new Map([['quilt',{pivot}]]));
};
const state={x:0,z:0,distance:0,clock:0,roomRevision:'room',textiles:stock(),physicalEpoch:1};
const grasp={...state,actionId:'pinch',progress:1,fabricOperation:{action:'grasp_fabric',hand:'right',uv,start:centre.toArray()}};
const frame=(x,p=V(x,1,0))=>({joints:{ForearmL:[x,.7,0],HandL:[x,.4,0]},pads:pads(p),physicalFrame:{x}});
const near=(a,b,tol=1e-10)=>assert.ok(Math.abs(a-b)<tol,[a,b].join(' vs '));

test('odometry, scene revision, epoch, rig and clock use independent evidence',()=>{
 const a=poseStamp(state,1,true);
 const check=d=>sweepBreak(a,poseStamp({...state,...d},1+H,true));
 assert.equal(check({roomRevision:'paint',x:.02,distance:.02}),undefined);
 assert.equal(check({x:.02,distance:.01}),'odometry');
 assert.equal(check({distance:-.01}),'odometry');
 assert.equal(check({physicalEpoch:2}),'reposition');
 assert.equal(check({portraitDigest:'new'}),'model');
 assert.equal(check({clock:5}),'clock-gap');
 assert.equal(check({clock:-.01}),'clock-gap');
 assert.equal(sweepBreak(a,poseStamp(state,1,false)),'authority');
});

test('a wrist sweep still moves material after a miss, discontinuities cannot sweep wrist or pads',()=>{
 // A free patch intersects the interior of a wrist path but neither endpoint.
 // Use the actual controller colliders and full shell, with a separate free-fall control.
 function cross(change){
   const q=make(),m=patch('cloth-1',0),initial=pack(m);
   let colliders;
   const capture=(_,shapes)=>{colliders=shapes;return {accepted:true};};
   q.update(grasp,()=>frame(-.12),true,0,capture);
   assert.equal(q.read().outcome,'missed');
   q.update({...state,clock:H,...change},()=>frame(.12),true,1.01*H,capture);
   const report=stepCloth([m],colliders,[],[],{gravity:0});
   const impulse=m.p.reduce((sum,p,i)=>sum+(p.x-m.prev[i].x)/(m.stepSeconds*constraints(m).inv[i]),0);
   const dx=Math.max(...m.p.map((p,i)=>p.x-initial.p[i][0]));
   return {colliders,impulse,dx,report,m};
 }
 const live=cross({});
 assert.ok(live.report.workBoundJ>0&&live.impulse>0&&live.dx>0);
 assert.ok(live.m.contacts.resident);
 for(const change of [{physicalEpoch:2},{clock:1},{x:1,distance:0},{silk:true}]){
   const empty=cross(change);
   for(const {segment:{a,oldA,b,oldB}} of empty.colliders){assert.ok(a.equals(oldA));assert.ok(b.equals(oldB));}
   near(empty.dx,0);near(empty.impulse,0);near(empty.report.workBoundJ,0);
   assert.ok(!empty.m.contacts.resident);
 }
 console.log('Controlled wrist crossing',JSON.stringify({impulseNs:live.impulse,maxTravelM:live.dx,workBoundJ:live.report.workBoundJ}));
});

test('rejected trials do not repeat a body or finger sweep or publish rejected contact',()=>{
 const q=make(),accept=()=>({accepted:true});
 q.update(state,()=>frame(-1),true,0,accept);
 q.update({...grasp,clock:H},()=>frame(0),true,H,()=>{throw Object.assign(new RangeError('Rejected'),{detail:{gain:10}});});
 const bad=q.read();assert.equal(bad.mechanics.accepted,false);assert.deepEqual(bad.contacts,{});
 let inspected=false;
 q.update({...state,clock:2*H},()=>frame(1),true,2*H,(_,shapes)=>{
   for(const {segment:{a,b,oldA,oldB}} of shapes){assert.ok(a.equals(oldA)&&b.equals(oldB));}
   inspected=true;return {};
 });
 assert.ok(inspected);
});

test('a hand centre or two non-opposing pads cannot acquire the quilt',()=>{
 for(const [pose,reason] of [
   [{hands:{right:centre.toArray()}},'no-hand-measurement'],
   [{pads:pads(centre,.055)},'pads-not-opposed'],
   [{pads:pads(centre.clone().add(V(.012,0,0)),.018)},'cloth-outside-opposing-pads'],
   [{pads:pads(centre,.021,.0001)},'pads-not-opposed']]){
   const q=make();
   q.update(grasp,()=>({...pose,physicalFrame:{sample:7}}),true,0,()=>({accepted:true}));
   const receipt=q.read();
   assert.equal(receipt.outcome,'missed');assert.equal(receipt.grip,null);
   assert.equal(receipt.contactDiagnostic.last.contactTest,reason);
   assert.equal(receipt.physicalFrame.sample,7);
 }
 const sheet=new Sheet();assert.equal(sheet.grab(uv,centre.clone().add(V(.001,0,0))),false);
 near(pinchDepth(padReading(pads(centre).right),centre,.01),.0155);
});

test('real quilt grip needs opposing contact on the accepted surface, then a measured opening',()=>{
 const q=make();
 q.update(grasp,()=>({pads:pads(centre)}),true,0);
 const captured=q.read();
 assert.equal(captured.outcome,'held');assert.ok(captured.mechanics.accepted);
 const release={...state,actionId:'open',progress:.7,fabricHold:captured.grip,fabricOperation:{action:'release_fabric',hand:'right',uv}};
 q.update(release,()=>({pads:pads(centre)}),true,1.1*H);
 assert.ok(q.sheet.grip);
 q.update(release,()=>({pads:pads(q.sheet.at(uv),.038)}),true,2.1*H);
 assert.equal(q.read().outcome,'released');assert.equal(q.sheet.grip,null);
 for(const restarted of [true,false]){
   const r=make(),hold={...state,fabricHold:captured.grip,quiltSurface:captured};
   if(!restarted)r.update(hold,()=>({pads:pads(centre)}),true,0);
   r.update({...hold,physicalEpoch:2},()=>frame(1.6),true,1.1*H);
   const lost=r.read();
   assert.equal(lost.outcome,'lost-contact');assert.equal(lost.grip,null);
   assert.equal(lost.mechanics.handForceEstimateN,0);
   assert.ok(r.sheet.at(uv).distanceTo(centre)<.04);
 }
});

test('a material point moving before capture is reassessed',()=>{
 const q=make();
 q.update(grasp,()=>({pads:pads(centre)}),true,0,([m])=>{
   for(const p of m.p)p.x+=.12;
   return {accepted:true};
 });
 const missed=q.read();assert.equal(missed.outcome,'missed');
 assert.equal(missed.contactDiagnostic.last.targetDriftMm,120);
 assert.equal(missed.grip,null);
});

test('workshop resumption cannot move a tool toward a remote pinch',()=>{
 const tool={kind:'needle',id:'needle-4',size:[.07,.003,.003],p:[0,.13,0],yaw:0,grip:.004,bottom:.002,press:0};
 const s=stock([],[tool]),view=textileController(new Group(),{},new Map());
 const take={...state,textiles:s,actionId:'take',progress:1,textileOperation:{action:'take_textile',hand:'right',id:tool.id,goal:tool.p}};
 view.update(take,()=>frame(1,V(...tool.p)),true,0);
 assert.ok(view.shop.holds.right);
 assert.equal(view.pending(take,1000).physicalFrame.x,1);
 const far=V(.046,.13,0);
 const move={...take,physicalEpoch:2,actionId:'move',textileOperation:{action:'move_textile',id:tool.id,goal:far.toArray(),hand:'right'}};
 view.update(move,()=>frame(1,far),true,1.1*H);
 assert.equal(view.shop.holds.right,undefined);
 near(view.shop.tools[0].p[0],0);
 assert.equal(view.shop.observation.effect,false);
 assert.equal(view.shop.events.at(-1).kind,'lost contact');
});

test('worn material follows an owner transform once, preserving velocity and leaving offcuts alone',()=>{
 const a=patch('cloth-1',0),b=patch('cloth-2',.2),c=patch('cloth-3',1);
 const s=new Workshop(stock([a,b,c]));
 s.seams=[{kind:'stitch',a:{id:a.id},b:{id:b.id}}];
 for(const m of s.meshes.slice(0,2)){
   m.anchor={joint:'Spine'};
   for(const p of m.prev)p.y-=.001;
 }
 s.repositionWorn(state,{...state,x:1.2,z:1});
 for(const [i,m] of s.meshes.entries()){
   near(m.p[0].x-[a,b,c][i].p[0].x,i===2?0:1.2);
   near(m.p[0].y-m.prev[0].y,i===2?0:.001);
 }
});

test('a skipped, rejected or reset wardrobe frame cannot sweep the old actor transform',()=>{
 const m=patch('wardrobe/shirt',0);m.referenceP=m.p.map(p=>p.clone());
 const article={m,inv:constraints(m).inv};
 const sample=(v,x,reset=false)=>worldSurfaces([article],new Matrix4().makeTranslation(x,0,0),v,()=>true,reset).meshes[0];
 sample(1,-.5);
 const moved=sample(2,-.4);near(moved.p[0].x-moved.worldStart[0].x,.1);
 for(const [v,x,reset] of [[3,1,true],[6,-1,false],[7,2,false],[8,-2,false]]){
   m.rejection=v===7?{}:null;
   const w=sample(v,x,reset);
   assert.ok(w.p[0].equals(w.worldStart[0]));
 }
});

test('a wearable fastener has to meet the selected articulated surface',()=>{
 const joints={HandR:[0,.9,0],ForearmR:[.26,.9,0]};
 assert.equal(fastenerContact(joints,'HandR',V(0,.9,.12),.001).contact,false);
 assert.equal(fastenerContact(joints,'HandR',V(.075,.9,.044),.001).contact,true);
 assert.equal(fastenerContact(joints,'HandR',V(.25,.9,.044),.001).contact,false);
 assert.equal(fastenerContact(joints,'HandL',V(.075,.9,.044),.001).contact,false);
});

test('a selected garment patch requires opposed tips on its current triangles',()=>{
 const m=patch('wardrobe/shirt',0),unit=.0024;
 const group={id:'tops',lookup:m.p.map((_,i)=>({m,i}))};
 const k=m.faces[0][0],at=m.p[k].clone().divideScalar(unit);
 function inspect(dx,reset=false){
   const index=at.clone().add(V(dx,-.009,0).divideScalar(unit)),thumb=at.clone().add(V(dx,.009,0).divideScalar(unit));
   const probes=[index,thumb].map(p=>({p,r:.012/unit,tip:true,prev:p.clone().sub(V(dx/unit,0,0))}));
   const hit={id:'tops',patch:[{i:3*k,weight:1,offset:V()}]};
   const hand={index,thumb,probes,pinch:index.clone().lerp(thumb,.5)};
   const contact={hands:{R:hand},holds:{R:hit}},shapes=[],handles=[];
   handContact(contact,[group],shapes,handles,reset);
   return {contact,shapes,handles};
 }
 const live=inspect(0);assert.ok(live.handles[0].capacityN>0);
 const stale=inspect(.5,true);
 assert.equal(stale.contact.holds.R,null);assert.equal(stale.handles.length,0);
 assert.ok(stale.shapes.every(s=>s.segment.a.equals(s.segment.oldA)));
});

test('a swept tool stops at a barrier, a clean release retains horizontal momentum',()=>{
 const y=.7,tool={kind:'needle',id:'needle-4',size:[.07,.003,.003],p:[0,y,0],yaw:0,grip:.004,bottom:.002,press:0};
 const barrier=box('drawer',[.055,y,0],[.008,.1,.1]);
 const s=new Workshop(stock([],[tool]));
 const run=(s,action,x,d=.020,env=[])=>{
   const at=V(x,y,0);
   const op={action,id:tool.id,hand:'right',goal:at.toArray()};
   assert.ok(s.step({pads:pads(at,d)},env,op,1,action));
 };
 run(s,'take_textile',0);run(s,'move_textile',.012,.020,[barrier]);
 assert.equal(s.events.at(-1).blocked,'drawer');
 assert.equal(s.holds.right,undefined);assert.equal(s.observation.effect,false);near(s.tools[0].p[0],0);
 const free=new Workshop(stock([],[tool]));
 run(free,'take_textile',0);run(free,'move_textile',.01);
 run(free,'release_textile',.01,.032);
 assert.equal(free.events.at(-1).kind,'released');assert.equal(free.holds.right,undefined);
 near(free.tools[0].p[0],.02);near(free.tools[0].vy,-9.81*H);
});

test('a refused wardrobe writeback rewinds both sides of an exchange, including tactile evidence',()=>{
 const a=patch('cloth-1',0),b=patch('wardrobe/b',0,.51);
 for(const p of a.prev)p.y=.52;
 for(const m of [a,b]){
   m.stepSeconds=H/4;
   m.contacts={other:true};m.contactNodes={other:new Set([3,4])};
 }
 const snap=m=>structuredClone([m.p,m.prev,m.contactNodes,m.contacts]);
 const before=[snap(a),snap(b)];
 let commits=0;
 const report=coupleSurfaces([a],[b],H,()=>{commits++;return false;});
 assert.equal(commits,1);assert.equal(report.accepted,false);
 assert.equal(report.energyChangeJ,0);assert.equal(report.normalImpulseNs,0);
 assert.deepEqual([snap(a),snap(b)],before);
});

test('a rejected release restores the prior constraint without reporting a successful opening',()=>{
 const q=make();
 q.update(grasp,()=>({pads:pads(centre)}),true,0);
 const capture=q.read();
 const opening={...state,actionId:'open',fabricHold:capture.grip,progress:.5,fabricOperation:{action:'release_fabric',uv,hand:'right'}};
 q.update(opening,()=>({pads:pads(centre,.035)}),true,H,()=>({accepted:false}));
 const rejected=q.read();
 assert.equal(rejected.outcome,'integration-rejected');
 assert.deepEqual(rejected.grip,capture.grip);
 assert.deepEqual(rejected.dynamics,capture.dynamics);
 assert.equal(rejected.mechanics.accepted,false);
});

test('gripping the far corner of a panel does not unlatch a remote fastener',()=>{
 const m=patch('cloth-1',0),s=new Workshop(stock([m]));
 const piece=s.piece(m.id),anchor={joint:'Spine',uv:[0,0],offset:[0,0,0]};
 piece.anchor=anchor;
 const far={id:m.id,uv:[m.width,m.length],hand:'right'},at=s.point(far);
 for(const action of ['take_textile','remove_textile']){
   s.step({pads:pads(at)},[],{action,...far,goal:at.toArray()},1,action,()=>({accepted:true}));
   assert.ok(s.holds.right);
 }
 assert.equal(s.observation.effect,false);assert.deepEqual(piece.anchor,anchor);
});

test('a newer accepted checkpoint supersedes local grip and invalidates the pending packet',()=>{
 const q=make(),accept=()=>({accepted:true});
 q.update(grasp,()=>({pads:pads(centre)}),true,0,accept);
 const old=q.pending();assert.ok(old.grip);
 const newer={...old,seq:old.seq+4,grip:null,dynamics:undefined};
 for(const name of ['positions','previous'])newer[name]=newer[name].map((x,i)=>i%3===0?x+1000:x);
 q.update({...state,quiltSurface:newer},()=>frame(-5),true,H,accept);
 assert.equal(q.sheet.grip,null);assert.ok(q.sheet.at(uv).x-centre.x>.99);
 assert.ok(q.pending().seq>newer.seq);
});

test('measured, unequal native pad radii require bilateral compression',()=>{
 assert.equal(padReading({thumb:[0,0,0],index:[.014,0,0]},true),undefined);
 const thumbRadiusM=.00875818873213845,indexRadiusM=.007091996729438942;
 const read=gap=>padReading({thumb:[0,0,0],index:[gap,0,0],radiusM:indexRadiusM,thumbRadiusM,indexRadiusM});
 const half=.00025,gap=.015;
 const point=V((gap+thumbRadiusM-indexRadiusM)/2,0,0);
 near(pinchDepth(read(gap),point,half),(thumbRadiusM+indexRadiusM+2*half-gap)/2);
 assert.equal(pinchDepth(read(gap),V(gap/2,0,0),half),0);
 assert.equal(pinchDepth(read(.0212),V(.0106,0,0),half),0);
 assert.ok(pinchDepth(read(.0212),V(.0106,0,0),PRESETS.quilt.thickness/2)>0);
});

test('a solved hand beyond a rotated obstruction cannot support a textile',()=>{
 const wall=box('partition',[0,1,0],[.02,.6,.8],.31);
 const arm={UpperArmR:[-.3,1,0],ForearmR:[-.12,1,0],HandR:[.06,1,0]};
 assert.equal(armBarrier(arm,'right',V(.09,1,0),[wall]),'partition');
 for(const p of Object.values(arm))p[1]=1.305;
 assert.equal(armBarrier(arm,'right',V(.09,1.305,0),[wall]),undefined);
});
