import test from 'node:test';
import assert from 'node:assert/strict';
import {Vector3,Matrix4} from 'three';
import {assemblePattern} from '../web/sewn-pattern.js';
import {PRESETS} from '../web/textile_presets.js';
import {constraints,stepCloth,acceptedMaterialSubsteps} from '../web/textile_physics.js';
import {mass} from '../web/textile_mesh.js';
import {wardrobeSolver,worldSurfaces} from '../web/wardrobe_textiles.js';
import {capturePhysical,restorePhysical} from '../web/host_checkpoint.js';
import {localResolution,updateAcceptedDense,useFull,checkpointAdaptive,restoreAdaptive,
        installConstitutiveHistory} from '../web/adaptive_garment.js';
import {wardrobePolicy,crossingSites,protectedNodes,expandPatch,requestFullResolution,lodPolicy,inspectPhysicalLOD,
        recordLOD} from '../web/physical_lod.js';

const N=12,h=.016,dt=1/120,center=6*(N+1)+6,policy={mode:'adaptive',spacingM:.065};
function panel(id,offset){
  const p=[],uv=[],faces=[];
  for(let y=0;y<=N;y++)for(let x=0;x<=N;x++){
    const k=p.length;
    p.push([offset+x*h,1+y*h,0]);uv.push([x*h,y*h]);
    if(x&&y)faces.push([k-N-2,k-N-1,k],[k-N-2,k,k-1]);
  }
  return {id,p,uv,faces,material:'cotton'};
}
function article(){
  const draft={panels:[panel('a',0),panel('b',N*h)],seams:[{name:'weld',
    a:['a',Array.from({length:N+1},(_,j)=>j*(N+1)+N)],
    b:['b',Array.from({length:N+1},(_,j)=>j*(N+1))]}]};
  const dense=assemblePattern(draft,'sewn',PRESETS.cotton);
  dense.stepSeconds=dt;
  return {draft,dense,m:dense,extra:new Map(),slot:'top',group:{id:dense.id}};
}
function adapt(a,attention={},sites=[],p=policy){
  const report={adaptive:[]};
  assert.equal(localResolution(a,attention,p,new Set(sites),report),true,JSON.stringify(report));
  return report;
}
function motion(m){
  const inv=constraints(m).inv,impulse=new Vector3();
  let kinetic=0;
  for(let i=0;i<m.p.length;i++){
    const velocity=m.p[i].clone().sub(m.prev[i]).divideScalar(m.stepSeconds);
    impulse.addScaledVector(velocity,1/inv[i]);
    kinetic+=velocity.lengthSq()/(2*inv[i]);
  }
  return {impulse,kinetic};
}

test('moving patch retains contact addresses, history, impulse and welded chart identity',()=>{
  const a=article(),d=a.dense,faces=d.faces;
  for(const [i,p] of d.p.entries())d.prev[i].add(new Vector3(-.0002,.00003,p.x*.0002));
  d.prev[center].z+=.00015;
  d.contactNodes.handR=new Set([center]);
  d.contactEstimate={forceN:1.5};
  d.contacts={handR:true};
  const history=d.faces.flatMap((_,i)=>[.002+i*1e-7,.001,0]);
  installConstitutiveHistory(d,history);
  const start=motion(d),p=d.p.map(q=>q.clone()),previous=d.prev.map(q=>q.clone());
  adapt(a,{},[center]);
  const {m,binding}=a;
  assert.ok(m.faces.length<faces.length);
  assert.equal(a.dense,d);
  assert.equal(d.faces,faces);
  assert.deepEqual(d.p,p);
  assert.deepEqual(d.prev,previous);
  assert.deepEqual(d.relaxedStrain,history);
  assert.ok(Math.abs(mass(m)-mass(d))<1e-12);
  const end=motion(m);
  assert.ok(end.impulse.distanceTo(start.impulse)<1e-10);
  assert.ok(end.kinetic<=start.kinetic+1e-10);
  assert.ok(binding.update().sharedJoinErrorM<1e-12);
  assert.deepEqual(m.joins[0].lengths,d.joins[0].lengths);
  for(const [i,[u,v]] of m.joins[0].marks.entries()){
    assert.equal(u,v);
    assert.equal(binding.sourceIndex[u],d.joins[0].marks[i][0]);
  }
  for(const i of expandPatch(d,[center]))assert.ok(binding.retained.has(i));
  assert.deepEqual(m.contactNodes.handR,new Set([binding.retained.get(center)]));
  assert.deepEqual(m.contactEstimate,d.contactEstimate);
  assert.notEqual(m.contactEstimate,d.contactEstimate);
  assert.ok(m.relaxedStrain.some(x=>x!==0));
  assert.ok(constraints(m).tris.every((t,i)=>t.q.every((v,j)=>v===m.relaxedStrain[3*i+j])),
    'coarse solver must read the projected constitutive history');
  const next=center+1;
  m.contactNodes.handR=new Set([binding.retained.get(next)]);
  updateAcceptedDense(a);
  assert.deepEqual(d.contactNodes.handR,new Set([next]));
  assert.deepEqual(d.relaxedStrain,history);
  assert.equal(useFull(a),true);
  assert.equal(a.m,d);
  assert.equal(d.faces,faces);
});

test('non-affine velocities conserve impulse when lifting an accepted patch to full resolution',()=>{
  const a=article(),d=a.dense;
  for(const [i,v] of d.prev.entries())v.add(new Vector3(-.0002,.00003,Math.sin(i)*.0001));
  const original=motion(d);
  adapt(a,{},[center]);
  const coarse=motion(a.m);
  assert.ok(coarse.impulse.distanceTo(original.impulse)<1e-10);
  assert.ok(coarse.kinetic<=original.kinetic+1e-10);
  updateAcceptedDense(a);
  const lifted=motion(d);
  assert.ok(lifted.impulse.distanceTo(coarse.impulse)<1e-10,'coarse to fine linear momentum');
  assert.ok(lifted.kinetic<=coarse.kinetic+1e-10);
  assert.ok(useFull(a));
  assert.deepEqual(motion(a.m),lifted);
});

test('offscreen motion, contact, strain and folds refine without gaze',()=>{
  const away={gaze:{origin:[.1,.1,.5],direction:[0,0,1]}};
  const {dense:d}=article();
  const interior=()=>protectedNodes(d,away).has(center);
  assert.equal(interior(),false);
  d.contactNodes.body=new Set([center]);
  assert.ok(interior());
  d.contactNodes.body.clear();
  d.prev[center].x+=2*d.material.thickness;
  assert.ok(interior());
  d.prev[center].copy(d.p[center]);
  d.p[center].x+=.005;d.prev[center].copy(d.p[center]);
  assert.ok(interior(),'stationary in-plane stretch');
  // Fold one side by 90° around an existing column without stretching it.
  const fold=article().dense,axis=fold.p[center].x;
  for(const [i,q] of fold.p.entries())if(q.x>axis){
    q.z=q.x-axis;q.x=axis;fold.prev[i].copy(q);
  }
  const crease=protectedNodes(fold,away);
  assert.ok(crease.has(center)&&!crease.has(center+3),'stationary isometric fold');
});

test('gaze and construction refine only a local patch and release after quiet updates',()=>{
  const a=article(),d=a.dense,p=d.p[center].toArray(),gaze={origin:[p[0],p[1],.2],direction:[0,0,-1]};
  const baseline=protectedNodes(d);
  const focus=protectedNodes(d,{gaze});
  assert.ok(!baseline.has(center)&&focus.has(center));
  const touch=protectedNodes(d,{points:[{kind:'touch',p}]});
  const sewing={points:[{kind:'construction',p}]},working=protectedNodes(d,sewing);
  assert.ok(touch.size<working.size&&working.size<d.p.length);
  const other=d.p.findIndex(q=>Math.abs(q.x-18*h)<1e-12&&q.y===1+6*h);
  assert.ok(other>=0&&!working.has(other));
  adapt(a,sewing);
  const loaded=a.m;
  assert.ok(loaded.faces.length<d.faces.length);
  for(const i of working)assert.ok(a.binding.retained.has(i));
  adapt(a);adapt(a);
  assert.equal(a.m,loaded);
  adapt(a,sewing); // A fresh manipulation interrupts release.
  adapt(a);adapt(a);
  assert.equal(a.m,loaded);
  adapt(a);
  assert.ok(a.m.faces.length<loaded.faces.length);
  const released=a.m;
  adapt(a);
  assert.equal(a.m,released);
  adapt(a,{gaze});
  assert.ok(a.binding.retained.has(center));
});

test('full refinement requests are owner-scoped, nested and reversible',()=>{
  const a={},b={},opts={policy:{...policy}};
  assert.deepEqual(lodPolicy(opts,a),policy);
  const first=requestFullResolution(a),second=requestFullResolution(a);
  assert.equal(lodPolicy(opts,b).mode,'adaptive');
  first();first();
  assert.equal(lodPolicy(opts,a).mode,'full');
  second();
  assert.deepEqual(lodPolicy(opts,a),policy);
  assert.equal(lodPolicy({policy:{mode:'legacy'}},b).mode,'legacy');
  const sample=article(),report=adapt(sample);
  Object.assign(report,{lod:policy,accepted:true,elapsedMs:1});
  recordLOD(a,report,[sample]);
  const reading=inspectPhysicalLOD(a);
  assert.equal(reading.articles[0].physicalFaces,sample.m.faces.length);
  assert.equal(reading.articles[0].visualFaces,sample.dense.faces.length);
  reading.articles.length=0;
  assert.equal(inspectPhysicalLOD(a).articles.length,1);
  assert.equal(inspectPhysicalLOD(b),null);
});

// Exercise actual portable encoding, contact order and topology readback.
function host(a){
  const sim={weave:{step(){}},contact15:{live:new Map(),holds:{},hands:{}}};
  const fit=wardrobeSolver(sim,{projectParticle(){}});
  fit.pattern={articles:[a],checkpointAdaptive,restoreAdaptive,checkpoint:()=>({}),restoreCheckpoint(){}};
  const body={checkpoint:({mesh})=>({native:{garments:{textiles:fit.checkpoint(mesh)}}}),
              restoreCheckpoint:(row,state,{installMesh})=>fit.restoreCheckpoint(row.native.garments.textiles,installMesh)};
  const idle={checkpoint:()=>({}),restoreCheckpoint(){}};
  return {state:{physicalEpoch:3,clock:0},wall:0,room:{quiltPhysics:idle,textiles:idle},body};
}
test('cold wardrobe restore retains the exact support, moving patch and next contact mapping',async()=>{
  const a=article(),b=article(),original=b.dense;
  for(const v of a.dense.prev)v.z-=.0001;
  a.dense.contactNodes.handR=new Set([center]);
  adapt(a,{},[center]);
  updateAcceptedDense(a);
  adapt(a);
  assert.equal(a.lod.quiet,1);
  const left=host(a),right=host(b),packet=JSON.parse(JSON.stringify(await capturePhysical(left)));
  assert.equal((await restorePhysical(right,packet)).readback,true);
  assert.equal(b.dense,original);
  assert.deepEqual(b.lod,a.lod);
  const malformed=structuredClone(packet);
  malformed.payload.body.native.garments.textiles.entries[0].adaptive.lod.required.data.push(original.p.length);
  await assert.rejects(restorePhysical(right,malformed),/resolution checkpoint/);
  assert.deepEqual(await capturePhysical(right),packet);
  assert.deepEqual(b.binding.sourceIndex,a.binding.sourceIndex);
  assert.deepEqual(b.binding.retained,a.binding.retained);
  assert.deepEqual(b.dense.contactNodes,a.dense.contactNodes);
  for(const q of [a,b]){
    q.m.contactNodes.handR=new Set([q.binding.retained.get(center+1)]);
    updateAcceptedDense(q);
  }
  assert.deepEqual(b.dense.contactNodes,a.dense.contactNodes);
  assert.deepEqual(await capturePhysical(right),await capturePhysical(left));
  // Release under uniform motion above the floor. Both hosts must accept
  // the same physical interval and advance fine history identically.
  for(const q of [a,b]){
    const {m}=q;
    const result=stepCloth([m],[],m.links,[],{dt,gravity:0,preferIterations:true,
      captureMaterialSubsteps:new Set([m.id])});
    assert.ok(result.checked&&result.unresolvedJ===0);
    const steps=result[acceptedMaterialSubsteps].map(r=>({seconds:r.seconds,p:r.rows[0].p}));
    assert.ok(Math.abs(steps.reduce((sum,s)=>sum+s.seconds,0)-dt)<1e-14);
    installConstitutiveHistory(q.dense,q.binding.advanceHistory(q.dense,steps));
    updateAcceptedDense(q);
    assert.equal(q.dense.contactNodes.handR?.size??0,0);
  }
  assert.deepEqual(await capturePhysical(right),await capturePhysical(left));
});

test('room CCD sees previous root motion across reduction and promotion',()=>{
  const a=article(),root=x=>new Matrix4().makeTranslation(x,0,0);
  a.inv=constraints(a.m).inv;
  worldSurfaces([a],root(1),4,()=>false);
  adapt(a);
  for(const frame of [5,6]){
    if(frame===6)assert.ok(useFull(a));
    const [mesh]=worldSurfaces([a],root(frame-3),frame,()=>false).meshes;
    assert.equal(mesh.worldStart.length,a.m.p.length);
    for(const [i,p] of mesh.p.entries())
      assert.ok(Math.abs(p.x-mesh.worldStart[i].x-1)<1e-12);
  }
});

test('a transient failed chart is re-evaluated even at constant attention',()=>{
  const a=article(),required=protectedNodes(a.dense);
  a.lod={required,quiet:0,failed:true,spacing:policy.spacingM};
  const report={adaptive:[]};
  for(let i=0;i<2;i++)assert.equal(localResolution(a,{},policy,[],report),false);
  adapt(a);
  assert.equal(a.lod.failed,false);
});

test('a cold restore or late rollback cannot replay the last successful full request',()=>{
  const owner={articles:[article()],report:{accepted:true,adaptive:[],lod:{mode:'full'}}};
  recordLOD(owner,owner.report,owner.articles);
  assert.equal(inspectPhysicalLOD(owner).sequence,1);
  owner.report.rejected=true;
  assert.equal(inspectPhysicalLOD(owner).accepted,false);
  owner.report={accepted:true,lod:{mode:'full'}};
  assert.equal(inspectPhysicalLOD(owner).accepted,false);
  recordLOD(owner,owner.report,owner.articles);
  assert.equal(inspectPhysicalLOD(owner).sequence,2);
  assert.equal(inspectPhysicalLOD(owner).accepted,true);
});

test('physical and coupled witnesses target only the involved original article',()=>{
  const a=article(),b=article();
  adapt(a);adapt(b);
  b.m.id=b.binding.dense.id='other';
  const audit={examples:{body:[{a:[a.m.id,7],b:['skin',6]}]}};
  const affected=crossingSites([a,b],audit,true);
  assert.deepEqual([...affected.keys()],[a]);
  assert.deepEqual(affected.get(a),new Set(a.m.faces[7].map(i=>a.binding.sourceIndex[i])));
  const local=crossingSites([a,b],{examples:{}},false,[
    {depth:1e-4,b:b.binding.dense,bIds:[5,4,3]},
    {depth:0,a:a.binding.dense,aIds:[2,3,4]}
  ]);
  assert.deepEqual([...local.keys()],[b]);
  assert.deepEqual(local.get(b),new Set([5,4,3]));
});

test('unqualified worn charts require explicit adaptive mode and always honor full scopes',()=>{
  const owner={},state={policy:{skinLOD:true}},on={policy:{mode:'adaptive',spacingM:.035}};
  assert.equal(wardrobePolicy(undefined,owner).mode,'legacy');
  assert.equal(wardrobePolicy(state,owner).mode,'legacy');
  assert.equal(lodPolicy(state).mode,'adaptive');
  assert.deepEqual(wardrobePolicy(on,owner),on.policy);
  const done=requestFullResolution(owner);
  for(const hint of [undefined,state,on])assert.equal(wardrobePolicy(hint,owner).mode,'full');
  done();
  assert.equal(wardrobePolicy(on,owner).mode,'adaptive');
});

test('protection reasons count distinct loaded vertices and report overlap without changing the chart',()=>{
  const d=article().dense;
  d.contactNodes.handR=new Set([center]);
  d.contactNodes.body=new Set([center]);
  const support=expandPatch(d,[center]),audit={};
  const accepted=protectedNodes(d,{},support,audit);
  assert.deepEqual(accepted,protectedNodes(d,{},support));
  assert.equal(audit.required,accepted.size);
  assert.equal(audit.required+audit.unprotected,d.p.length);
  assert.deepEqual(audit.sites.directContact,{inclusive:1,only:1});
  assert.deepEqual(audit.sites.extraSupport,{inclusive:support.size-1,only:support.size-1});
  assert.equal(audit.sites.boundary.only,accepted.size-support.size);
  d.p[center].x+=.006;
  const focus={gaze:{origin:[...d.p[center].toArray().slice(0,2),.1],direction:[0,0,-1]}};
  const loaded=protectedNodes(d,focus,support,audit);
  assert.deepEqual(loaded,protectedNodes(d,focus,support));
  assert.deepEqual(audit.sites.directContact,{inclusive:1,only:0});
  assert.ok(audit.sites.strain.inclusive>1&&audit.sites.relativeMotion.inclusive>1);
  assert.ok(audit.compressions>0&&audit.extensions>0&&audit.sites.gaze.inclusive>0);
});

test('an unseen pad sweep wakes a quiet island and refines the witnessed material before contact',async()=>{
  const {PhysicalIslandSleep,islandBounds}=await import('../web/physical_sleep.js');
  const {capsule,describeCollider}=await import('../web/room_fabric.js');
  const {projectCapsules}=await import('../web/textile_contact.js');
  const a=article(),d=a.dense;
  const away={gaze:{origin:[.1,1,.5],direction:[0,0,1]}};
  adapt(a,away);
  const i=d.p.findIndex((_,i)=>!a.binding.retained.has(i));
  assert.ok(i>=0);
  const quiet=new PhysicalIslandSleep({quietSeconds:dt}),meshes=[d];
  const bounds=islandBounds(meshes);
  quiet.environment(bounds,[],describeCollider);
  quiet.observe(quiet.before(meshes),meshes,{dt,supported:true,report:{checked:true,accepted:true}});
  assert.equal(quiet.sleeping,true);
  const initial=d.p[i].clone(),old=initial.clone(),next=initial.clone();
  old.z=.05;next.z=-.05;
  const pad=capsule('finger',next,next,.002,old,old);
  assert.ok(quiet.environment(bounds,[pad],describeCollider));
  assert.equal(quiet.sleeping,false);
  const {witnesses}=projectCapsules(d,[pad],constraints(d).inv,dt,null,true,true);
  const ids=new Set(witnesses.flatMap(w=>w.a===d?w.aIds:w.bIds));
  assert.ok(ids.has(i));
  adapt(a,away,ids);
  for(const k of expandPatch(d,ids))assert.ok(a.binding.retained.has(k));
  assert.deepEqual(d.p[i],initial);
  assert.deepEqual(d.contactNodes,{},'a predicted touch cannot issue a tactile receipt');
});
