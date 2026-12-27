import test from 'node:test';
import assert from 'node:assert/strict';
import {Matrix4,Vector3,Mesh,BoxGeometry} from 'three';
import {authoredPiece,fitPiece,ringPattern,sewEdge,settlePlacement,projectSkin,worldSurfaces,wardrobeSolver} from '../web/wardrobe_textiles.js';
import {garmentBarrier} from '../web/garments.js';
import {PRESETS} from '../web/textile_presets.js';
import {constraints,stepCloth} from '../web/textile_physics.js';
import {shellEnergy} from '../web/textile_shell.js';

function tube(id,columns=20,rows=5,r=.1){
 const pattern=ringPattern(columns,rows);
 const rest=pattern.uv.map(([i,j])=>new Vector3(r*Math.sin(i*Math.PI*2/columns),.9-.03*j,r*Math.cos(i*Math.PI*2/columns)));
 return authoredPiece(id,PRESETS.jersey,rest,pattern);
}
test('a resized closed article conserves material, shape memory, seam topology and velocity',()=>{
 const article=tube('arbitrary-pattern'),{m,inv}=article;
 const original=m.faces,source=m.referenceP;
 assert.ok(shellEnergy(constraints(m),1/45).membraneJ<1e-15);
 m.relaxedStrain[3]=.093;
 m.prev[6].x-=.003;
 assert.ok(fitPiece(article,[.6,2,1.25]));
 assert.deepEqual(constraints(m).inv,inv);
 assert.equal(constraints(m).tris[1].q[0],.093);
 assert.equal(m.faces,original);
 assert.ok(m.faces.some(f=>f.includes(19)&&f.includes(0)));
 assert.ok(Math.abs(m.p[6].x-m.prev[6].x-.003)<1e-12);
 assert.equal(m.referenceP[5].x,.6*source[5].x);
 assert.ok(Math.abs(m.p.at(-1).y-.66)<1e-10);
 assert.ok(fitPiece(article,[1,1,1]));
 for(let i=0;i<source.length;i++)assert.ok(m.referenceP[i].distanceTo(source[i])<1e-12);
});
test('a room-space correction returns to the native article once, in local units',()=>{
 const article=tube('test-contact'),matrix=new Matrix4().makeRotationY(Math.PI/2).scale(new Vector3(.8,.8,.8)).setPosition(1,.5,.2);
 const surface=worldSurfaces([article],matrix,2,(v,apply)=>{assert.equal(v,2);apply();return true;});
 const {m}=article,p=m.p[0].clone(),[room]=surface.meshes;
 room.p[0].x+=.01;
 room.prev[0].x+=.006;
 assert.ok(surface.commit());
 assert.equal(surface.commit(),false);
 assert.ok(Math.abs(m.p[0].z-p.z-.0125)<1e-10);
 assert.ok(Math.abs(m.prev[0].z-p.z-.0075)<1e-10);
});
test('an unanchored article falls under gravity with the workshop step and no pinned vertices',()=>{
 const {m}=tube('unanchored');
 const before=shellEnergy(constraints(m),1/45);
 for(let i=0;i<5;i++)stepCloth([m],[],[],[]);
 assert.ok(constraints(m).inv.every(w=>w>0));
 assert.ok(m.p.every((q,i)=>q.y<m.referenceP[i].y-.05));
 assert.ok(m.tension<1e-10);
 assert.ok(shellEnergy(constraints(m),1/45).totalJ<before.totalJ);
});

test('private pattern constructor is used once, with no second dynamics or body pin',()=>{
 const {m}=tube('import-test',12,4);
 const p=Float32Array.from(m.p.flatMap(q=>q.toArray().map(x=>x/.0024)));
 const active={rest:p.slice(),meshes:[],constraint:[],seams:[]};
 const contact15={live:new Map(),clock:0,hands:{},holds:{},hitCount:0,reports:{},total:0};
 let initializations=0;
 const weave={upper:{P:p,V:new Float32Array(p.length),step(){
   initializations++;
   this.active=active;
   assert.fail('legacy integration ran after article publication');
 }},step(){assert.fail('legacy wardrobe dynamics ran');}};
 const list=[{id:'mock',cloth:true,o:{visible:true}}];
 const kit=wardrobeSolver({contact15,weave,joints:{}},{projectParticle(){}});
 const config={identity:{top:'x'},axes:{top:[1,1,1]},material:{top:PRESETS.jersey},topology:()=>({width:12,rows:4}),anchored:false};
 for(let i=0;i<3;i++){
   contact15.clock++;weave.step({list},1/45);kit.step(config,1/45,{});
 }
 assert.equal(initializations,1);
 assert.equal(kit.articles.length,1);
 assert.equal(kit.articles[0].m.id,'wardrobe/x/tops/0');
 assert.ok(kit.report.checked&&kit.report.substeps>0);
 assert.ok(p[1]<active.rest[1]-5);
 assert.ok(kit.articles[0].inv.every(w=>w>0));
 const prior=kit.articles[0];
 config.axes.top=[1,1.25,1];
 weave.step({list},1/45);
 kit.step(config,1/45,{});
 assert.equal(initializations,1);
 assert.equal(kit.articles[0],prior);
 assert.equal(kit.articles[0].factors[1],1.25);
 const saved=prior.m.p.map(p=>p.clone()),velocity=prior.m.prev.map(p=>p.clone());
 const metric=prior.m.referenceP;
 const expected={gain:7,initialEnergy:1,retries:4};
 kit.trace=()=>{throw Object.assign(new RangeError('Unresolved cloth energy'),{detail:expected});};
 config.axes.top=[1,1.5,1];
 contact15.holds.L={id:'tops'};
 kit.step(config,1/45,{});
 assert.equal(kit.report.rejected,true);
 assert.equal(kit.articles[0],prior);
 assert.equal(prior.m.referenceP,metric);
 assert.deepEqual(prior.m.p,saved);
 assert.deepEqual(prior.m.prev,velocity);
 assert.equal(contact15.holds.L,null);
 const surface=kit.surfaces(new Matrix4());
 assert.deepEqual(surface.meshes[0].rejection,{reason:'Unresolved cloth energy',...expected});
 assert.equal(surface.commit(),false);
 kit.trace=null;
 kit.step(config,1/45,{});
 assert.ok(!kit.report.rejected);
 assert.ok(!prior.m.rejection);
 assert.equal(prior.factors[1],1.5);
 const last=prior.m.p.map(v=>v.clone()),history=prior.m.relaxedStrain;
 config.identity.top='alternate';
 kit.step(config,1/45,{});
 assert.notEqual(kit.articles[0],prior);
 assert.deepEqual(prior.m.p,last);
 config.identity.top='x';
 kit.step(config,1/45,{});
 assert.equal(kit.articles[0],prior);
 assert.equal(prior.m.relaxedStrain,history);
 assert.ok(prior.m.p.some((p,i)=>!p.equals(last[i])));
});
test('an unrepresentable fit cannot poison live positions or material history',()=>{
 const a=tube('fit'),state=JSON.stringify(a.m);
 for(const size of [1e300,1e-200,0,-1,NaN]){
   assert.throws(()=>fitPiece(a,[size,1,1]),{name:'FitGeometryError'});
   assert.equal(JSON.stringify(a.m),state);
 }
});
test('sewn extensions follow their parent cloth through both sides of the material link',()=>{
 const liner=tube('liner',12,4,.08),panel=tube('panel',12,4,.09);
 const links=sewEdge(panel.m,Array.from({length:12},(_,i)=>i),[liner.m]);
 for(const link of links){
   assert.equal(link.a.id,'panel');
   assert.equal(link.b.id,'liner');
   assert.ok(link.b.binding.w.every(w=>w>=0));
   assert.ok(Math.abs(link.slack-.01)<1e-9);
 }
 const meshes=[liner.m,panel.m];
 for(const m of meshes)assert.ok(constraints(m).inv.every(x=>x>0));
 for(const p of [panel.m.p,panel.m.prev])for(const q of p)q.x+=.001;
 const before=liner.m.p.reduce((s,p)=>s+p.x,0);
 const report=stepCloth(meshes,[],links,[],{dt:1/180,preferIterations:true});
 assert.ok(report.checked);
 assert.ok(links.some(h=>h.forceEstimateN>0));
 assert.ok(liner.m.p.reduce((s,p)=>s+p.x,0)>before);
});

test('first wear uses posed skin metres on both fresh and cached occupancy grids',()=>{
 const o=new Mesh(new BoxGeometry(.12,.08,.05,5,4,3));
 const source=o.geometry.attributes.position.array.slice(),item={o,source,k:'Surface'};
 const n=source.length/3,B=new Float32Array(n*12);
 const barrier=garmentBarrier({fabric:{B,base:[[item,n]]},list:[item]});
 for(const dx of [.013,.013,-.072]){
   for(let i=0;i<n;i++)for(let d=0;d<3;d++)
     B[12*i+d]=(source[i*3+d]+(d===0?dx:0))/.0024;
   barrier.prepare();
   const rest=new Vector3(.06,.02,.03),m={p:[rest.clone()],prev:[new Vector3()]};
   barrier.place(m);
   assert.ok(m.p[0].distanceTo(rest.add(new Vector3(dx,0,0)))<1e-7);
   assert.deepEqual(m.p,m.prev);
 }
});

test('initial contact equilibration reduces prestress without moving already worn articles',()=>{
 const fresh=tube('fresh',12,5),worn=tube('other',12,5);
 const {m}=fresh;
 m.p[18].x+=.022;
 m.prev[18].copy(m.p[18]);
 worn.m.stepSeconds=1/45;
 worn.m.prev[2].x+=.01;
 const prior=JSON.stringify(worn.m),history=m.relaxedStrain.slice();
 const report=settlePlacement([m,worn.m],{project(){}},1/45);
 assert.ok(report.relaxedJ<report.initialJ/2);
 assert.deepEqual(m.p,m.prev);
 assert.deepEqual(m.relaxedStrain,history);
 assert.equal(JSON.stringify(worn.m),prior);
});

test('at first contact neighboring material reaches one side of an ambiguous thin support',()=>{
 const rest=[new Vector3(),new Vector3(.01,0,0),new Vector3(0,.02,0),new Vector3(.01,.02,0)];
 const pose=rest.map((v,i)=>v.clone().setZ(i===1?-.0001:.0002));
 const {m}=authoredPiece('band',PRESETS.jersey,rest,{faces:[[0,1,2],[2,1,3]],uv:rest.map(q=>[q.x,q.y])},pose);
 const plate={project(p,old){
   if(Math.abs(p.z)>=.01)return false;
   p.z=Math.sign(old.z)*.01;
   return true;
 }};
 projectSkin(m,plate);
 assert.ok(m.p.every(q=>q.z===.01));
 assert.deepEqual(m.p,m.prev);
 assert.ok(shellEnergy(constraints(m),1/45).membraneJ<1e-15);
});
