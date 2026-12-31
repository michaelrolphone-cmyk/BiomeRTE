import {test} from 'node:test';
import assert from 'node:assert/strict';
import * as T from 'three';
import {responseAt,implicitContactCompliance,implicitContactMetric,implicitMaterialObjective,makeShell,authoredTube,shellEnergy,beginShell,solveShell,endShell} from '../web/textile_shell.js';
import {mass,panel,V,pack,unpack,cut} from '../web/textile_mesh.js';
import {stepCloth,constraints} from '../web/textile_physics.js';
import {PRESETS} from '../web/textile_presets.js';
import {textileController} from '../web/textile_view.js';
import {wardrobeMaterial} from '../web/garments.js';
import {Workshop} from '../web/textile_shop.js';
import {H,box,capsule} from '../web/room_fabric.js';

const near=(a,b,tol=1e-10)=>assert.ok(Math.abs(a-b)<tol, a+' expected '+b);
const swatch=(material=PRESETS.jersey,y=.15)=>panel({id:'cloth-1',width:.16,length:.12,pitch:.04,center:[0,y,0],material});
const stock=m=>({epoch:'e',seq:0,serial:1,pieces:[pack(m)],tools:[],holds:{},seams:[],events:[]});

test('coupled stress and diagonal tangent are derivatives of the stored energy, including relaxation',()=>{
 const h=1e-6;
 for(const {response:r} of Object.values(PRESETS)){
   const q=[.013,-.03,.007],x=[-.016,.042,.032];
   const {stress,diagonal}=responseAt(r,x,q);
   for(let j=0;j<3;j++){
     const at=sign=>responseAt(r,x.map((e,i)=>e+(i===j?sign*h:0)),q);
     const a=at(1),b=at(-1);
     near((a.energy-b.energy)/(2*h),stress[j],1e-5);
     near((a.stress[j]-b.stress[j])/(2*h),diagonal[j],2e-4);
   }
 }
});
test('material energy is indifferent to rigid motion, frame orientation and rest refinement',()=>{
 const m=swatch(),s=makeShell(m);
 for(const p of m.p)p.applyAxisAngle(V(.2,.7,-1).normalize(),.92).add(V(4,-3,2));
 near(shellEnergy(s,H).membraneJ,0);
 near(shellEnergy(s,H).bendingJ,0);
 const total=s.inv.reduce((a,v)=>a+1/v,0);near(total,mass(m));
 for(const p of m.p)p.x*=1.07;
 for(const [i,p] of m.prev.entries())p.copy(m.p[i]);
 const before=shellEnergy(s,H).totalJ;
 beginShell(s,H);for(let i=0;i<10;i++)solveShell(s,H);endShell(s,H);
 assert.ok(shellEnergy(s,H).totalJ<before);
});
test('material history survives subdivision and reload and stays on the source element',()=>{
 const m=swatch();m.relaxedStrain=m.faces.flatMap((_,i)=>[i/100,.01,.02]);
 const parts=cut(m,V(-.2,.15,.011),V(.2,.15,.011),V(0,1,0),.01,()=> 'cloth-2');
 assert.equal(parts.length,2);
 const sum=parts.reduce((s,p)=>s+mass(p),0);near(sum,mass(m));
 for(const part of parts){
   const fresh=unpack(JSON.parse(JSON.stringify(pack(part))));
   const shell=makeShell(fresh);
   for(const t of shell.tris){
     const f=m.faces[Math.round(t.q[0]*100)];
     const source=new T.Triangle(...f.map(i=>V(...m.uv[i],0)));
     for(const j of t.face){const p=V(...part.uv[j],0);near(source.closestPointToPoint(p,V()).distanceTo(p),0)};
   }
 }
});
test('closed skirt seam has the authored metric with zero initial energy and a sewn waist only',()=>{
 const columns=12,rows=4,rest=[];
 for(let r=0;r<=rows;r++)for(let c=0;c<columns;c++){
   const a=c*2*Math.PI/columns,k=1+.1*r+.04*Math.sin(4*a);
   rest.push(Math.cos(a)*k,-.35*r,Math.sin(a)*k);
 }
 const mat=wardrobeMaterial('Custom~OrchidCropJeans~CourtTennisSkirt','bottom');
 assert.equal(mat.name,'elastane');
 const s=authoredTube(rest,columns,rows,[.8,1.3,1],.18,mat);
 s.m.referenceP.forEach((p,i)=>{s.m.p[i].copy(p);s.m.prev[i].copy(p);});
 const E=shellEnergy(s,H);near(E.membraneJ+E.bendingJ,0);
 assert.equal(s.inv.filter(x=>!x).length,columns);
 for(let i=columns;i<s.m.p.length;i++)s.m.p[i].y-=.002;
 beginShell(s,H);for(let i=0;i<6;i++)solveShell(s,H);
 assert.ok(s.m.p[columns].y>s.m.prev[columns].y-.002);
 near(s.m.p[0].distanceTo(s.m.prev[0]),0);
});
test('damped force-free translation converges exactly across timestep changes',()=>{
 for(const schedule of [[H,H],[H/2,H/2,H],[H/3,H/3,H/3,H]]){
   const m=swatch();
   for(const old of m.prev)old.x-=schedule[0]*.3;
   for(const dt of schedule)stepCloth([m],[],[],[],{dt,gravity:0});
   near((m.p[0].x-m.prev[0].x)/m.stepSeconds,.3*Math.exp(-2*H*m.material.response.drag),1e-8);
 }
});
test('a withdrawn pad and a broken stitch cannot report a successful hold',()=>{
 const m=swatch(),s=stock(m);
 const at=[0,.15,0],uv=[.08,.06];
 s.holds.right={id:m.id,at,gap:.02,offset:[0,0,0],uv};
 const shop=new Workshop(s);
 const target=[.045,.15,0];
 shop.step({pads:{right:{thumb:[.022,.15,0],index:[.068,.15,0]}}},[],{action:'move_textile',hand:'right',id:m.id,goal:target},1,'pull');
 assert.equal(shop.holds.right,undefined);
 assert.equal(shop.observation.effect,false);
 assert.equal(shop.observation.touches.right.lost,true);
 near(shop.observation.touches.right.forceEstimateN,0);
 const extra=swatch(PRESETS.jersey,.17);extra.id='cloth-2';s.pieces.push(pack(extra));
 s.holds={};s.seams.push({id:'join-3',kind:'stitch',a:{id:m.id,uv},b:{id:extra.id,uv},slack:.001,stiffnessNPerM:100,strengthN:.00001});
 const joined=new Workshop(s);joined.step({},[],null,0,'');
 assert.equal(joined.seams.length,0);
 assert.equal(joined.events.at(-1).kind,'join failed');
});
test('enrolled driver canvas contract keeps material bump pitch independent from the print',()=>{
 const old=globalThis.document;
 try{
   globalThis.document={createElement:()=>({getContext:()=>({fillRect(){}})})};
   const m=swatch({...PRESETS.cotton,color:'#797979',pattern:'stripe'});
   const v=textileController(new T.Group(),{},new Map());
   v.update({textiles:stock(m)},null,false);
   const mat=v.layer.getObjectByName(m.id).material;
   assert.notEqual(mat.map,mat.bumpMap);
   near(mat.bumpMap.repeat.x,m.width*m.material.construction.threadsPerMetre[0]/2);
 }finally{globalThis.document=old;}
});
test('a clamped vertical swatch settles under its own weight through save and reload',()=>{
 let m=swatch();
 const clamps=[];
 for(let i=0;i<m.p.length;i++){
   const [u,v]=m.uv[i];
   m.p[i].set(u-.08,.27-v,0);m.prev[i].copy(m.p[i]);
   if(v===0)clamps.push({id:m.id,uv:m.uv[i],goal:m.p[i].clone(),stiffnessNPerM:10000});
 }
 const initial=shellEnergy(constraints(m),H).totalJ;
 for(let i=0;i<45;i++){
   const report=stepCloth([m],[],[],clamps);
   assert.ok(report.checked);
   assert.ok(shellEnergy(constraints(m),m.stepSeconds).totalJ<=initial+1e-6);
   if(i===12){
     const restored=unpack(JSON.parse(JSON.stringify(pack(m))));
     near(restored.stepSeconds,m.stepSeconds);
     near(shellEnergy(constraints(restored),restored.stepSeconds).totalJ,
       shellEnergy(constraints(m),m.stepSeconds).totalJ,1e-8);
     m=restored;
   }
 }
 const weight=mass(m)*9.81;
 near(clamps.reduce((s,c)=>s+c.forceEstimateN,0),weight,.02*weight);
 assert.ok(m.p.every((p,i)=>p.distanceTo(m.prev[i])/m.stepSeconds<.001));
});
test('measured opening during release differs from a slip, absent hand or unopened fingers',()=>{
 const m=swatch(),s=stock(m),at=[0,.15,0],uv=[.08,.06];
 s.holds.right={id:m.id,at,gap:.02,offset:[0,0,0],uv};
 const cmd={action:'release_textile',hand:'right',id:m.id};
 function run(x,gap,exists=true){
   const shop=new Workshop(s);
   const right={thumb:[x-gap/2,.15,0],index:[x+gap/2,.15,0]};
   const pose=exists?{pads:{right}}:{};
   for(const u of [.22,1])shop.step(pose,[],cmd,u,'release');
   assert.ok(shop.observation.complete);
   return shop;
 }
 const open=run(0,.034);
 assert.ok(open.observation.effect);assert.equal(open.events.at(-1).kind,'released');
 near(open.events.at(-1).gapM,.034);assert.equal(open.holds.right,undefined);
 for(const missed of [run(.1,.034),run(0,.02),run(0,.05,false)]){
   assert.ok(!missed.observation.effect);
   assert.ok(!missed.events.some(e=>e.kind==='released'));
 }
});
for(const gap of [PRESETS.cotton.thickness,.00054,.0005])test('consecutive strokes through a stitched stack at '+gap+' m '+
 (gap<PRESETS.cotton.thickness?'reject unpowered separation and roll back':'preserve mass and finite contact'),()=>{
 const pieces=[0,1].map(i=>panel({id:'cloth-'+(i+1),width:.075,length:.145,
   center:[0,.009+i*gap,0],material:PRESETS.cotton}));
 const s=stock(pieces[0]);s.pieces.push(pack(pieces[1]));s.serial=2;
 const shop=new Workshop(s),initial=pieces.reduce((a,m)=>a+mass(m),0);
 assert.ok(shop.stitch({id:'needle-3',thread:7},V(0,.009,.015)));
 const support=box('table',[0,-.01,0],[1,.02,1]);
 for(let j=0;j<6;j++){
   shop.slice(V(-.040+j*.011,.010,-.009),V(-.029+j*.011,.010,-.009),.007);
   const boundary=()=>structuredClone({
     seams:shop.seams,meshes:shop.meshes.map(m=>({p:m.p.map(p=>p.toArray()),prev:m.prev.map(p=>p.toArray()),
       step:m.stepSeconds,faces:m.faces,uv:m.uv,history:constraints(m).tris.map(t=>Array.from(t.q))}))});
   const before=boundary(),accepted=shop.step({},[support],null,0,'');
   near(shop.meshes.reduce((a,m)=>a+mass(m),0),initial);
   const report=shop.observation.integration;
   if(gap<PRESETS.cotton.thickness){
     // Raising the top fabric 20 microns off a supported stack requires
     // positive work. Neither a stationary table nor a cut supplies it.
     assert.equal(accepted,false);
     assert.equal(report.accepted,false);assert.equal(report.reason,'Unresolved cloth energy');
     assert.equal(report.workBoundJ,0);assert.ok(report.gain>report.workToleranceJ);
     assert.ok(report.unresolvedJ>report.workToleranceJ);
     assert.deepEqual(boundary(),before);
     for(const m of shop.meshes){
       assert.ok(m.p.every((p,i)=>p.equals(m.prev[i])));
       assert.equal(m.stepSeconds,undefined);
       // No accepted interval exists. The retained state has zero velocity.
       const e=shellEnergy(constraints(m),H);
       assert.equal(e.kineticJ,0);assert.ok(Number.isFinite(e.totalJ));
     }
     continue;
   }
   assert.equal(accepted,true);assert.ok(report.checked&&report.unresolvedJ<1e-7);
   for(const m of shop.meshes){
     assert.ok(Number.isFinite(shellEnergy(constraints(m),m.stepSeconds).totalJ));
     assert.ok(m.tension<.01);
   }
 }
 assert.ok(shop.meshes.every(m=>m.faces.length>20));
 assert.equal(shop.seams.length,1);
});
test('a needle moving above two panels does not launch them off the table',()=>{
 const panels=[0,1].map(i=>panel({id:'cloth-'+(i+1),width:.075,length:.145,
   center:[0,.009+i*PRESETS.cotton.thickness,0],material:PRESETS.cotton}));
 const s=stock(panels[0]);s.pieces.push(pack(panels[1]));s.serial=3;
 const start=[.07,.011,.204],goal=[-.04,.013,.028];
 s.tools=[{id:'needle-3',kind:'needle',size:[.07,.003,.003],p:start,yaw:0,thread:2,press:0}];
 s.holds.right={id:'needle-3',at:start,offset:[0,0,0],gap:.036};
 const shop=new Workshop(s),table=box('bench',[0,-.01,0],[1,.02,1]);
 const cmd={action:'move_textile',id:'needle-3',goal,hand:'right'};
 for(let i=1;i<=75;i++){
   const u=i/75,at=V(...start).lerp(V(...goal),u*u*(3-2*u));
   const right={index:at.clone().add(V(-.018,0,0)).toArray(),thumb:at.add(V(.018,0,0)).toArray()};
   shop.step({pads:{right}},[table],cmd,u,'move');
   assert.ok(shop.observation.integration.unresolvedJ<1e-7);
   for(const m of shop.meshes)assert.ok(m.p.every(p=>p.y>.0089&&Math.abs(p.z)<.073));
 }
 assert.ok(shop.act(shop.tools[0],1,[]));assert.equal(shop.seams.length,1);
});
test('refining an existing rail contact does not launch a fine swatch',()=>{
 const dt=1/180;
 for(const xs of [[0],[-.055,.055]]){
   const m=panel({material:PRESETS.jersey,id:'swatch',width:.24,length:.16,pitch:.02,center:[0,.095,0]});
   const rails=xs.map(x=>capsule('rail'+x,V(x,.04,-.12),V(x,.04,.12),.03));
   const s=constraints(m),initial=shellEnergy(s,dt).totalJ;
   let retries=0;
   for(let i=0;i<22;i++){
     const report=stepCloth([m],rails,[],[],{dt});
     retries+=report.iterationRetries;
     assert.ok(shellEnergy(s,m.stepSeconds).totalJ<=initial+1e-8);
     assert.ok(m.tension<.04);
   }
   assert.ok(retries>0);
   assert.ok(Math.max(...m.p.map(p=>p.y))<.095);
 }
});

test('implicit contact metric has positive compliance bounded by actual inertial compliance',()=>{
 const m=swatch(),s=makeShell(m),dt=H;
 for(let i=0;i<m.p.length;i++){m.p[i].x*=1.15;m.p[i].y+=.003*Math.sin(i);}
 const q=implicitContactCompliance(s,dt),a=implicitContactCompliance(s,dt/100);
 assert.equal(q.length,s.inv.length);
 for(let i=0;i<q.length;i++)for(let j=0;j<3;j++){
   assert.ok(q[i].getComponent(j)>0&&q[i].getComponent(j)<=s.inv[i]);
   assert.ok(a[i].getComponent(j)>=q[i].getComponent(j));
 }
 assert.ok(q.some((v,i)=>v.x<s.inv[i]*.9));
});

test('global implicit material gradient differentiates the exact full nonlinear energy',()=>{
 const m=swatch();m.integration={shell:'coupled-implicit'};const s=makeShell(m);
 for(let i=0;i<m.p.length;i++){m.p[i].x*=1.12;m.p[i].y+=.006*Math.sin(i);m.p[i].z*=.93;}
 beginShell(s,H);m.p[4].x+=.001;m.p[5].y-=.002;
 const metric=implicitContactMetric(s,H,{gradient:true});
 for(let i=0;i<m.p.length;i++)for(let j=0;j<3;j++){
   const p=m.p[i],v=p.getComponent(j),h=1e-7;p.setComponent(j,v+h);const a=implicitMaterialObjective(s,H);p.setComponent(j,v-h);const b=implicitMaterialObjective(s,H);p.setComponent(j,v);
   near((a-b)/(2*h),metric.gradient[3*i+j],1e-7);
 }
});
