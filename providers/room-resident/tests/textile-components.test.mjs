import {test} from 'node:test';
import assert from 'node:assert/strict';
import {H,capsule} from '../web/room_fabric.js';
import {V,panel,pack,unpack,mass,area} from '../web/textile_mesh.js';
import {PRESETS} from '../web/textile_presets.js';
import {stepCloth,constraints} from '../web/textile_physics.js';
import {Workshop} from '../web/textile_shop.js';

const patch=(id,x,y=.2)=>panel({id,width:.075,length:.145,material:PRESETS.cotton,center:[x,y,0]});
const center=m=>({id:m.id,uv:[.0375,.0725]});
const copy=m=>unpack(structuredClone(pack(m)));
const state=ms=>({pieces:ms.map(pack),tools:[],events:[],seams:[],holds:{},epoch:'test',seq:0,serial:9});
const near=(x,y,tol=1e-10)=>assert.ok(Math.abs(x-y)<tol,[x,y].join(' vs '));

test('disjoint refinement and simultaneous hand traction retain separate work checks',()=>{
 const a=patch('a',0),b=patch('b',2),single=copy(a),profile={};
 b.refinement=4;b.refinementPhase=1;
 const hand=(x,side)=>({...center(a),side,uv:[.0375+x,.0725],goal:V(x,.201,0),capacityN:1});
 const hands=[hand(-.024,'left'),hand(.024,'right')];
 const report=stepCloth([a,b],[],[],hands,{profile});
 const control=stepCloth([single],[],[],hands.map(h=>({...h})));
 assert.equal(report.components.length,2);
 assert.equal(report.components[1].substeps,16);
 assert.equal(report.components[0].substeps,control.substeps);
 assert.deepEqual(pack(a),pack(single));
 assert.ok(report.checked&&report.components.every(r=>r.checked));
 assert.ok(hands.every(h=>h.forceEstimateN<=1&&h.forceEstimateN>0));
 assert.equal(profile.candidatePairs,profile.orderedPairs);
 assert.ok(profile.contactMs>0&&profile.membraneMs>0&&profile.bendingMs>0);
});
test('swept approach, seam and handle goals couple currently separate pieces',()=>{
 for(const kind of ['motion','seam','grip']){
   const a=patch('a',0),b=patch('b',.15);
   const seams=[],handles=[];
   if(kind==='motion')b.prev.forEach(p=>p.x+=.1);
   if(kind==='seam')seams.push({a:center(a),b:center(b),slack:.2});
   if(kind==='grip')handles.push({...center(b),goal:V(.02,.2,0),capacityN:1});
   const r=stepCloth([a,b],[],seams,handles,{adaptive:false});
   assert.equal(r.components.length,1,kind);
 }
});
test('unexpected projection beyond predicted flight rewinds and merges before accepting',()=>{
 const a=patch('a',0),b=patch('b',0,.225);
 const force={id:'moving',project(p){if(p.y>=.225)return false;p.y=.225;return true;}};
 const r=stepCloth([a,b],[force],[],[],{adaptive:false,gravity:0});
 assert.equal(r.merges,1);
 assert.deepEqual(r.components[0].ids,['a','b']);
 assert.equal(a.refinementPhase,1);
});
test('failed component restores geometry, prior velocities, history and seam reactions',()=>{
 const a=patch('a',0),b=patch('b',2),c=patch('c',0,.201);
 b.refinement=2;b.refinementPhase=1;
 const seam={a:center(a),b:center(c),slack:.001,forceEstimateN:.4,strain:.003};
 const ms=[a,b,c];ms.forEach(m=>constraints(m));
 const saved=JSON.stringify([ms.map(pack),seam]);
 const invalid={id:'bad',project(p){if(p.x<1)return false;p.x=NaN;return true;}};
 assert.throws(()=>stepCloth(ms,[invalid],[seam],[]),/Nonfinite cloth state/);
 assert.equal(JSON.stringify([ms.map(pack),seam]),saved);
 assert.ok(stepCloth(ms,[],[seam],[]).checked);
});
test('numeric rejection rolls back an actual blade split and leaves the workshop usable',()=>{
 const s=state([patch('cloth-1',0)]);
 s.tools.push({id:'scissors-2',kind:'scissors',p:[-.08,.2,.009],press:0,yaw:0,grip:.004,bottom:.004});
 s.holds.right={id:'scissors-2',gap:.034,offset:[0,0,0],at:s.tools[0].p};
 const shop=new Workshop(s),trace=[];
 const cmd={id:'scissors-2',action:'operate_tool',hand:'right',pressure:1};
 const pose={pads:{right:{thumb:[-.09,.2,.009],index:[-.07,.2,.009]}}};
 shop.trace=e=>trace.push(e);
 const invalid={id:'bad',project(p){p.y=NaN;return true;}};
 assert.equal(shop.step(pose,[invalid],cmd,1,'close'),false);
 assert.ok(trace.some(x=>x.kind==='cut'));
 assert.ok(!shop.observation.effect&&shop.observation.failed);
 assert.equal(shop.events.at(-1).kind,'integration rejected');
 assert.equal(shop.tools[0].press,0);
 assert.equal(shop.meshes.length,1);
 assert.deepEqual(shop.meshes[0].faces,s.pieces[0].faces);
 assert.ok(shop.step(pose,[],cmd,1,'retry'));
 assert.equal(shop.meshes.length,2);
 near(shop.meshes.reduce((n,m)=>n+mass(m),0),mass(s.pieces[0]));
});
test('sustained floor traction converges to the drag plus kinetic-friction solution',()=>{
 for(const hz of [45,90,180,360])for(const direction of [-1,1]){
   const material=PRESETS.jersey,r=material.response,dt=1/hz;
   const m=panel({material,width:.12,length:.1,id:'slide',center:[0,material.thickness*.5,0]});
   const p=m.p[0],x=p.x,v=.35;
   for(const old of m.prev)old.x-=direction*v*dt;
   const a=9.81*r.kineticFriction,b=r.drag,t=Math.log1p(v*b/a)/b;
   for(let j=0;j<Math.ceil(t/dt)+2;j++)stepCloth([m],[],[],[],{dt});
   near((p.x-x)*direction,(v-a*t)/b);
   near(p.distanceTo(m.prev[0]),0);
 }
});
test('the blade severs only intersected threads, then the cut panels can be restitched and reloaded',()=>{
 const shop=new Workshop(state([patch('a',0),patch('b',0,.201)]));
 const needle={id:'needle-3',thread:1};
 for(const z of [0,.03])assert.ok(shop.stitch(needle,V(0,.2,z)));
 const [crossed,clear]=shop.seams,initial=shop.meshes.reduce((n,m)=>n+mass(m),0);
 const stroke=y=>shop.slice(V(-.05,y,0),V(.05,y,0),.007);
 assert.equal(stroke(.22),false);
 assert.equal(shop.seams.length,2);
 assert.ok(stroke(.2));
 assert.deepEqual(shop.seams.map(s=>s.id),[clear.id]);
 assert.ok(shop.events.some(e=>e.kind==='thread cut'&&e.id===crossed.id));
 assert.equal(shop.meshes.length,4);
 assert.ok(shop.stitch(needle,V(0,.2,-.025)));
 const saved=new Workshop(JSON.parse(JSON.stringify(shop.snapshot())));
 assert.equal(saved.seams.length,2);
 for(const s of saved.seams)assert.ok(saved.point(s.a)&&saved.point(s.b));
 near(saved.meshes.reduce((n,m)=>n+mass(m),0),initial);
});
test('nearly collinear cuts keep both slit tips and remove a sub-thickness diagonal sliver',()=>{
 const m=patch('a',0),initial=mass(m);
 for(const v of m.prev)v.x-=.0002;
 m.relaxedStrain=m.faces.flatMap(()=>[.01,.02,.03]);
 const shop=new Workshop(state([m]));
 assert.ok(shop.slice(V(-.05,.2,-.009),V(-.01,.2,-.009),.007));
 assert.ok(shop.slice(V(-.008,.2,-.00899),V(.025,.2,-.009),.007));
 const [result]=shop.meshes;
 assert.equal(shop.meshes.length,1);
 assert.equal(result.faces.length,25);
 near(mass(result),initial);
 assert.deepEqual(result.relaxedStrain,result.faces.flatMap(()=>[.01,.02,.03]));
 for(const [i,v] of result.prev.entries())near(result.p[i].x-v.x,.0002);
 for(const x of [-.01,-.008,.025])assert.ok(result.p.some(p=>Math.abs(p.x-x)<1e-9));
 for(const f of result.faces)for(let i=0;i<3;i++){
   const a=result.uv[f[i]],b=result.uv[f[(i+1)%3]];
   const altitude=2*area(result,f)/Math.hypot(a[0]-b[0],a[1]-b[1]);
   assert.ok(altitude>=m.material.thickness,altitude);
 }
});
test('a finite projection larger than the energy budget cannot poison the next frame',()=>{
 const m=patch('a',0);constraints(m);
 const snapshot=structuredClone(pack(m));
 const bad={id:'bad',project(p){p.y=1;return true;}};
 assert.throws(()=>stepCloth([m],[bad],[],[]),/Unresolved cloth energy/);
 assert.deepEqual(pack(m).p,snapshot.p);
 assert.deepEqual(pack(m).prev,snapshot.prev);
 assert.ok(stepCloth([m],[],[],[]).checked);
});

test('saved seq 517 reproduces the native energy failure only with the intersecting forearm',async()=>{
 const {readFileSync}=await import('node:fs');
 const {toolShapes}=await import('../web/textile_shop.js');
 const saved=JSON.parse(readFileSync(new URL('../benchmarks/fixtures/stitched-cut.json',import.meta.url)));
 const {firstCollider:c,state,strokes:[stroke]}=saved;
 for(const m of state.pieces)m.material={...PRESETS[m.material.name],name:m.material.name};
 const table=state.tools.find(t=>t.kind==='table');
 const run=clearance=>{
   const s=new Workshop(structuredClone(state));
   const point=a=>V(a[0],a[1]+clearance,a[2]);
   const arm=capsule('resident',point(c.a),point(c.b),c.r,point(c.oldA),point(c.oldB));
   assert.ok(s.slice(V(...stroke.start),V(...stroke.end),stroke.depth));
   assert.deepEqual(s.meshes.map(m=>m.faces.length),[17,17]);
   const before=JSON.stringify(s.snapshot());
   try{
     return stepCloth(s.meshes,[arm,...s.tools.flatMap(t=>toolShapes(t))],s.seams,[]);
   }catch(error){
     assert.equal(JSON.stringify(s.snapshot()),before);
     throw error;
   }
 };
 // A diagnostic shift of the same moving capsule by its overlap depth
 // isolates the collider. The production reach uses calibrated rotation.
 const depth=table.p[1]+.009+c.r-c.b[1];
 near(depth,.039553095354456);
 assert.throws(()=>run(0),error=>{
   assert.equal(error.message,'Unresolved cloth energy');
   near(error.detail.gain,32.85584224648369,1e-5);
   near(error.detail.workBoundJ,.003835170393317415,1e-8);
   return true;
 });
 assert.equal(run(depth).unresolvedJ,0);
});
