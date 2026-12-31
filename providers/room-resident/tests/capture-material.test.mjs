import test from 'node:test';
import assert from 'node:assert/strict';
import {Matrix4,Vector3,Mesh,MeshBasicMaterial,BufferGeometry,BufferAttribute,Scene} from 'three';
import {garmentControls} from '../web/garments.js';
import {ringPattern,wardrobeSolver} from '../web/wardrobe_textiles.js';
import {outfitKey,patternVersion,measurementBlock} from '../web/ivory-cloud.js';
import {posedBodySurface} from '../web/textile_kinematic_surface.js';
import {PRESETS} from '../web/textile_presets.js';
import {assemblePattern} from '../web/sewn-pattern.js';
import {reduceDraft,denseBinding,updateAcceptedDense,installConstitutiveHistory} from '../web/adaptive_garment.js';
import {constraints} from '../web/textile_physics.js';
import {refineCaptureMaterial,bindCaptureRig} from '../web/capture_material.js';
import {checkpointMesh,encodePhysicalValue,capturePhysical,restorePhysical} from '../web/host_checkpoint.js';
import {Sheet,box} from '../web/room_fabric.js';
import {Workshop} from '../web/textile_shop.js';

function panel(id,x){
  const p=[],faces=[],uv=[];
  for(let j=0;j<9;j++)for(let i=0;i<9;i++){
    p.push([x+i*.01,1+j*.01,0]);uv.push([i*.01,j*.01]);
    if(i&&j){const k=9*j+i;faces.push([k-10,k-9,k],[k-10,k,k-1]);}
  }
  return {id,p,faces,uv,material:'cotton'};
}
const draft={panels:[panel('A',0),panel('B',.08)],seams:[{name:'weld',
  a:['A',Array.from({length:9},(_,i)=>i*9+8)],b:['B',Array.from({length:9},(_,i)=>i*9)]}]};
function fixture(){
  const dense=assemblePattern(draft,'shirt',PRESETS.cotton);
  const cut=reduceDraft(draft,PRESETS.cotton,.5);
  const m=assemblePattern(cut.draft,dense.id,dense.material);
  const group={id:m.id,lookup:dense.p.map((_,i)=>({m:dense,i}))};
  const a={dense,m,group,binding:denseBinding(draft,cut,m,dense.material)};
  m.stepSeconds=1/240;
  for(const p of m.p){p.x*=1.001;p.z=.03+p.y*.003;}
  for(const [i,q] of m.prev.entries())q.copy(m.p[i]).addScalar(-.000005);
  updateAcceptedDense(a);constraints(dense);constraints(m);
  installConstitutiveHistory(dense,dense.relaxedStrain.map((_,i)=>.00015*Math.cos(i)));
  const drawn=[];
  const wardrobeTextiles={articles:[a],report:{checked:true},drawCapture:()=>drawn.push(dense.p.map(p=>p.clone()))};
  const item={id:'skin',o:{visible:true,geometry:{index:{array:[0,1,2]}}}};
  const B=new Float64Array(36);
  for(const [i,p] of [[0,0,-1],[0,2,-1],[1,0,-1]].entries())B.set(p.map(c=>c/.0024),12*i);
  const sim={wardrobeTextiles,fabric:{base:[[item,3]],B},contact15:{hands:{},holds:{}}};
  const matrix=new Matrix4().makeScale(.9,.9,.9).setPosition(.25,0,.08);
  const body={captureSimulation:()=>({sim,matrix})};
  const room={quiltPhysics:{},textiles:{},contactShapes:()=>[]};
  const state={clock:13.8};
  const snapshot=()=>encodePhysicalValue([checkpointMesh(m),checkpointMesh(dense),sim.contact15,state]);
  const run=()=>refineCaptureMaterial({body,room,state});
  return {drawn,a,run,snapshot,sim,room,state,matrix};
}

test('authored welded charts preserve accepted pose, velocity and history through a private solve',()=>{
  const {drawn,a,run,snapshot}=fixture(),before=snapshot(),result=run();
  assert.equal(result.status,'resolved',JSON.stringify(result));
  assert.equal(result.physicalFaces[0].accepted,a.m.faces.length);
  assert.equal(result.physicalFaces[0].authored,256);
  assert.ok(a.m.faces.length<256);
  assert.equal(result.articles[0].faces,a.dense.faces);
  assert.ok(result.before.kineticJ>0&&result.before.membraneJ>0);
  assert.ok(result.after.totalJ<result.before.totalJ);
  assert.equal(result.unresolvedJ,0);
  assert.deepEqual(snapshot(),before);
  assert.equal(drawn.length,1);
  assert.deepEqual(drawn[0],result.articles[0].p);
  assert.ok(drawn[0].every((p,i)=>p.distanceTo(a.dense.p[i])<.001&&p.z>.03));
  assert.ok(drawn[0].some((p,i)=>!p.equals(a.dense.p[i])));
  assert.equal('articles' in JSON.parse(JSON.stringify(result)),false);
  const second=run();
  assert.equal(second.skinTopologyReused,true);
  assert.deepEqual(drawn[0],drawn[1]);
  for(const p of [...a.m.p,...a.m.prev])p.x+=.025;
  updateAcceptedDense(a);
  assert.equal(run().status,'resolved');
  assert.ok(drawn[2].every((p,i)=>Math.abs(p.x-drawn[0][i].x-.025)<1e-10));
});

test('rejected, stale or missing material inputs never reach the renderer',()=>{
  const {run,drawn,sim,a,state}=fixture();
  sim.wardrobeTextiles.report.rejected=true;
  assert.match(run().reason,/Rejected/);
  sim.wardrobeTextiles.report.rejected=false;
  state.silk=true;
  assert.match(run().reason,/quilt/);
  state.silk=false;
  a.dense.prev[0].z+=.01;
  assert.match(run().reason,/endpoints/);
  updateAcceptedDense(a);
  sim.contact15.pointer={hit:{id:'different owner',patch:[]},cursor:new Vector3()};
  assert.match(run().reason,/material grip/);
  sim.contact15.pointer=null;
  a.dense.links.push({a:{id:'stale seam',uv:[0,0]},b:{id:'shirt',uv:[0,0]}});
  assert.match(run().reason,/seam/);
  assert.deepEqual(drawn,[]);
});

test('accepted quilt and held material use coupled scene geometry without advancing the sheet',()=>{
  const {run,drawn,room,state,sim,a}=fixture();
  const sheet=new Sheet();
  for(const q of [...sheet.p,...sheet.prev])q.x+=5;
  sheet.needsPlacement=false;
  sheet.viewerGrip={w:[[0,.25],[1,.25],[17,.25],[18,.25]],goal:sheet.p[0].clone().add(sheet.p[1]).add(sheet.p[17]).add(sheet.p[18]).multiplyScalar(.25)};
  const before=encodePhysicalValue(checkpointMesh(sheet.mesh));
  let rendered;
  room.quiltPhysics={sheet,drawCapture:p=>{rendered=p;},sequence:32};
  sim.contact15.pointer={hit:{id:'shirt',patch:[{i:0,offset:new Vector3(),weight:1}]},
    cursor:a.dense.p[0].clone().divideScalar(.0024)};
  state.silk=true;
  const result=run();
  assert.equal(result.status,'resolved',JSON.stringify(result));
  assert.equal(result.handles,2);
  assert.equal(result.articles.length,2);
  assert.equal(result.articles[1].id,'quilt');
  assert.equal(rendered.length,sheet.p.length);
  assert.notEqual(rendered,sheet.p);
  assert.equal(drawn.length,1);
  assert.equal(room.quiltPhysics.sequence,32);
  assert.deepEqual(encodePhysicalValue(checkpointMesh(sheet.mesh)),before);
});

test('workshop cut, thread, anchor and viewer grip survive the render-only solve',()=>{
  const {run,room,state}=fixture();
  const plan={epoch:4,seq:9,serial:20,events:[],tools:[],holds:{},
    pieces:[0,1].map(i=>({id:'cloth-'+i,width:.1,length:.1,center:[1.5,.7+i*.004,1],material:PRESETS.cotton})),
    seams:[{id:'join',kind:'stitch',a:{id:'cloth-0',uv:[.05,.05]},b:{id:'cloth-1',uv:[.05,.05]},slack:.004,strengthN:10}]};
  const shop=new Workshop(plan);
  for(const m of shop.meshes){m.stepSeconds=1/240;constraints(m);}
  const first=shop.meshes[0],anchor=first.anchor={uv:[.05,.05]};
  shop.anchorGoals=new Map([[anchor,first.p[4].clone()]]);
  shop.viewer={id:'cloth-1',uv:[0,0],goal:shop.meshes[1].p[0].clone()};
  state.textiles=plan;
  let drawn=0;
  room.textiles={shop,presentAccepted(){drawn++;}};
  assert.equal(shop.slice(new Vector3(1.525,.706,.92),new Vector3(1.525,.706,1.08),.008),true);
  assert.equal(shop.meshes.length,4);
  // The cut produced two pairs of lips. Replay the detached right-hand
  // pieces after real separation, keeping all attachment addresses.
  for(const piece of shop.meshes.filter(m=>m.parent))
    for(const q of [...piece.p,...piece.prev])q.x+=.012;
  const saved=shop.snapshot(),result=run();
  assert.equal(result.status,'resolved',JSON.stringify(result));
  assert.equal(result.articles.length,5);
  assert.equal(result.seams,1);
  assert.equal(result.handles,2);
  assert.deepEqual(shop.snapshot(),saved);
  assert.equal(drawn,1);
  shop.anchorGoals.clear();
  assert.match(run().reason,/attachment/);
  assert.equal(drawn,1);
});

test('a captured room support changes the solve and moving the posed skin refits the collision tree',()=>{
  const {run,room,sim,matrix,drawn}=fixture();
  const minY=()=>Math.min(...drawn.at(-1).map(p=>p.clone().applyMatrix4(matrix).y));
  const support=.89995;
  assert.equal(run().status,'resolved');
  assert.ok(minY()<support);
  room.contactShapes=()=>[box('workbench',[.3,support-.059,.1],[1,.1,1])];
  const table=run();
  assert.equal(table.status,'resolved',JSON.stringify(table));
  assert.ok(minY()>=support-1e-8);
  room.contactShapes=()=>[];
  const level=(support-PRESETS.cotton.thickness/2)/.9;
  const vertices=[[-1,level,-1],[0,level,1],[1,level,-1]];
  vertices.forEach((p,i)=>sim.fabric.B.set(p.map(x=>x/.0024),12*i));
  const skin=run();
  assert.equal(skin.status,'resolved',JSON.stringify(skin));
  assert.ok(skin.skinTopologyReused);
  assert.ok(minY()>=support-1e-8);
});

test('a residual body crossing is unresolved even when the shared energy test accepts',()=>{
  const {run,sim,drawn,snapshot}=fixture();
  const plane=[[-1,1.0341,-1],[0,1.0341,1],[1,1.0341,-1]];
  plane.forEach((p,i)=>sim.fabric.B.set(p.map(x=>x/.0024),12*i));
  const before=snapshot(),result=run();
  assert.equal(result.status,'unresolved',JSON.stringify(result));
  assert.match(result.reason,/contact/);
  assert.ok(result.after.contact.body>0);
  assert.equal(result.articles,undefined);
  assert.equal(drawn.length,0);
  assert.deepEqual(snapshot(),before);
});

test('fingertip contact on a translated and scaled rig converges on the same shutter',()=>{
  const {run,sim,a,matrix,drawn}=fixture();
  const initial=a.dense.p[0],scale=matrix.getMaxScaleOnAxis(),radius=.004;
  const q=initial.clone();
  q.y-=radius+(.00005+PRESETS.cotton.thickness/2)/scale;
  const p=q.clone().multiplyScalar(1/.0024);
  sim.contact15.hands.L={probes:[{p,prev:p,r:radius/.0024,tip:true}]};
  const result=run();
  assert.equal(result.status,'resolved',JSON.stringify(result));
  assert.ok(result.after.normalForceN>0);
  assert.ok(result.attempts.at(-1).maximumM<=1e-8);
  assert.ok(result.attempts.every((a,i)=>!i||a.maximumM<result.attempts[i-1].maximumM));
  assert.ok(drawn[0][0].distanceTo(q)>=radius+(PRESETS.cotton.thickness/2-1e-8)/scale);
  assert.deepEqual(p,q.clone().multiplyScalar(1/.0024));
});

test('a full-resolution snapshot stays full and visible clothing requires an accepted owner',()=>{
  const {run,a,sim,drawn}=fixture();
  a.m=a.dense;a.binding=null;
  const full=run();
  assert.equal(full.status,'resolved',JSON.stringify(full));
  assert.equal(full.acceptedFaces,full.authoredFaces);
  assert.equal(full.adaptiveArticles,0);
  sim.wardrobeTextiles.report.checked=false;
  assert.match(run().reason,/Unverified/);
  sim.wardrobeTextiles.articles=[];
  sim.list=[{cloth:true,o:{visible:true}}];
  assert.match(run().reason,/Unbound/);
  assert.equal(drawn.length,1);
});

test('local LOD conserves the accepted lifted velocity and actor-relative support frame',()=>{
  const {sim,matrix,a,run,drawn,snapshot}=fixture();
  a.lod={required:new Set([0]),quiet:0,spacing:.06,failed:false};
  a.slot='top';
  a.m.anchored=true;
  a.support=[{i:0,offset:a.dense.p[0].clone()}];
  sim.joints={Chest:{matrixWorld:matrix.clone()}};
  for(const [i,v] of a.m.prev.entries())v.y+=.00001*Math.sin(i);
  updateAcceptedDense(a);
  a.binding.update();
  assert.ok(a.binding.dense.prev.some((v,i)=>!v.equals(a.dense.prev[i])));
  const before=snapshot(),result=run();
  assert.equal(result.status,'resolved',JSON.stringify(result));
  assert.equal(result.handles,1);
  assert.ok(drawn[0][0].distanceTo(a.dense.p[0])<.001);
  assert.deepEqual(snapshot(),before);
});

function enrolledPatternFixture(){
  // Small labelled source with two leg sections and a torso. The current
  // skin no longer admits a fresh neutral cut in a standing pose.
  const p=[],ix=[];
  function section(x,r,y,Y){
    const start=p.length,n=16;
    for(const h of [y,Y])for(let i=0;i<n;i++){
      const a=2*Math.PI*i/n;
      p.push([x+r*Math.cos(a),h,r*.65*Math.sin(a)]);
      if(h===Y){const j=start+i,k=start+(i+1)%n;ix.push(j,k,j+n,k,k+n,j+n);}
    }
  }
  section(-.05,.043,.68,.8);section(.05,.043,.68,.8);section(0,.093,.8,1.17);
  const skin={id:'body',k:'Body',source:Float64Array.from(p.flat()),o:{visible:true,geometry:{index:{array:ix}}}};
  const top=[[.1,1.04,0],[-.1,1.04,0],[0,.98,.06],[0,1.06,.06],[0,1.06,-.06],
    [.045,1.08,.04],[.045,1.08,-.04],[-.045,1.08,.04],[-.045,1.08,-.04]];
  const bands=[-.05,-.04,.04,.05].map(x=>[x,1.17,0]);
  const ring=y=>Array.from({length:4},(_,i)=>[.03*i,y,.02]);
  function article(k,labels,points){
    const g=new BufferGeometry(),source=Float32Array.from(points.flat());
    g.setAttribute('position',new BufferAttribute(source.slice(),3));
    g.setAttribute('color',new BufferAttribute(new Float32Array(source.length).fill(.23),3));
    return {k,id:k,cloth:true,labels,source,o:new Mesh(g,new MeshBasicMaterial())};
  }
  const list=[article('Ivory',[['Body',5,top.length],['Strap',2,bands.length]],top.concat(bands)),
    article('Lime',[['Band',8,8],['Canvas shorts.L',16,12]],[.89,.90,.70,.77,.89].flatMap(ring))];
  const root=new Scene();for(const it of list)root.add(it.o);
  const B=new Float64Array(12*p.length);
  const sim={root,list,fabric:{base:[[skin,p.length]],B},contact15:{live:new Map(),hands:{},holds:{},clock:4}};
  sim.weave={step(){}};sim.contact15.drop=()=>{};
  const fabric=garmentControls({dragPlane(){},wardrobe:{[outfitKey]:['Ivory','Lime']}},sim);
  const surface=posedBodySurface(sim,[],PRESETS.wardrobe);
  const {cut}=measurementBlock(surface,null,true);
  const state={outfit:outfitKey,outfitPatternVersion:patternVersion,clock:4,execution:{cutOrigin:cut}};
  const body={captureSimulation:()=>({sim}),async updateAsync(s){
    fabric.layers(s,s.outfit);
    fabric.prepare(s,s.outfit,0);
    await fabric.finish(s,0,1/240,{},s.outfit,s.outfit,true);
  },checkpoint:({mesh,native})=>({native:{native:native(sim),garments:fabric.checkpoint(mesh)}}),
    restoreCheckpoint:({native},s,{installMesh,installNative},shift)=>{
      fabric.restoreCheckpoint(native.garments,installMesh,shift);
      installNative(sim,native.native);
    }};
  const idle={checkpoint:()=>({}),restoreCheckpoint(){}};
  const ctx={body,state,room:{textiles:idle,quiltPhysics:idle},wall:0,captureOnly:true};
  return {sim,body,state,ctx};
}

test('private cold mount and warm readback preserve the welded chart, current and previous poses and first-wear dye',async()=>{
  await assert.rejects(bindCaptureRig({updateAsync(){assert.fail();}},{}),/private/);
  const a=enrolledPatternFixture(),b=enrolledPatternFixture();
  await bindCaptureRig(a.body,a.state);
  await bindCaptureRig(b.body,b.state);
  const pattern=a.sim.wardrobeTextiles.pattern;
  const first=pattern.checkpoint();
  const top=pattern.articles[0],bottom=pattern.articles[1];
  assert.equal(top.item.sewn,undefined);
  for(const mesh of [top.m,bottom.m])for(const p of mesh.p)p.z+=.018;
  pattern.restoreCheckpoint({...first,prior:new Map(),report:{accepted:true}});
  const source=top.item.o.geometry.attributes.color;
  const ordinary=await capturePhysical({...a.ctx,captureOnly:false});
  assert.equal(Object.hasOwn(ordinary.payload.body.native.native.posed[0],'color'),false);
  const shirt=b.sim.wardrobeTextiles.articles[0];
  const address=shirt.group.lookup[4];
  for(const frame of [0,1]){
    top.m.p[4].y+=.003;
    top.view.draw();
    source.setXYZ(4,.1+frame*.1,.3,.4);
    const packet=await capturePhysical(a.ctx);
    await restorePhysical(b.ctx,packet);
    assert.equal(shirt.group.lookup[4],address);
    assert.deepEqual(shirt.m.p[4],top.m.p[4]);
    assert.deepEqual(shirt.m.prev[4],top.m.prev[4]);
    assert.equal(shirt.item.o.geometry.index.count,3*top.m.faces.length);
    assert.deepEqual(shirt.item.o.geometry.attributes.color.array,source.array);
  }
});

test('a partial closure restores the fly stop, open button and graded zipper from the accepted solve',async()=>{
  function machine(button,zip){
    const p=Float32Array.from(ringPattern(12,4).uv.flatMap(([i,j])=>
      new Vector3(.003*Math.sin(i*Math.PI/6),1-.01*j,.003*Math.cos(i*Math.PI/6)).divideScalar(.0024).toArray()));
    const pairs=[[0,1],[12,13],[24,25],[36,37]];
    const active={rest:p.slice(),meshes:[],constraint:[],seams:[],closure:{pairs}};
    const weave={upper:{P:p,V:new Float32Array(p.length),step(){this.active=active;}},step(){},button,zip};
    const sim={root:new Scene(),list:[{id:'panel',cloth:true,o:{visible:true}}],weave,joints:{},
      contact15:{live:new Map(),clock:0,hands:{},holds:{},hitCount:0,reports:{},total:0}};
    const fit=sim.wardrobeTextiles=wardrobeSolver(sim,{projectParticle(){}});
    const config={identity:{top:'panel'},axes:{top:[1,1,1]},anchored:false,
      material:{top:PRESETS.jersey},topology:()=>({width:12,rows:4})};
    weave.step(sim);
    fit.step(config,1/240,{clock:0});
    assert.ok(fit.report.checked&&!fit.report.rejected);
    const body={checkpoint:({mesh,native})=>({native:{native:native(sim),garments:{textiles:fit.checkpoint(mesh)}}}),
      restoreCheckpoint:({native},state,ops)=>{
        fit.restoreCheckpoint(native.garments.textiles,ops.installMesh);
        ops.installNative(sim,native.native);
      }};
    const idle={checkpoint:()=>({}),restoreCheckpoint(){}};
    const ctx={state:{clock:0},body,room:{textiles:idle,quiltPhysics:idle},captureOnly:true,wall:0};
    return {fit,weave,ctx};
  }
  const a=machine(false,.25),b=machine(true,1);
  const packet=await capturePhysical(a.ctx);
  await restorePhysical(b.ctx,packet);
  assert.equal(b.weave.button,false);
  assert.equal(b.weave.zip,.25);
  assert.deepEqual(b.fit.captureClosure(),a.fit.captureClosure());
  const {links}=b.fit.captureClosure();
  assert.equal(b.fit.articles[0].group.fasteners.length,1);
  assert.deepEqual(links.map(h=>h.slack),[1.95,1.95,1.95,1.95-1.75*.5].map(n=>n*.0024));
  assert.ok(links.every(h=>Number.isFinite(h.forceEstimateN)));
  packet.payload.body.native.native.fastening.links[2].a.binding.f[0]=0;
  await assert.rejects(restorePhysical(b.ctx,packet),/fastening/);
});

if(process.env.ROOM_CAPTURE_MEASURE==='1')test('measure distinct moving material poses and contact clearance',()=>{
  const {run,sim,a,drawn,snapshot,state}=fixture(),samples=[];
  const support=.89995,level=(support-PRESETS.cotton.thickness/2)/.9;
  [[-1,level,-1],[0,level,1],[1,level,-1]].forEach((p,i)=>sim.fabric.B.set(p.map(x=>x/.0024),12*i));
  for(let i=0;i<13;i++){
    if(i){
      for(const p of [...a.m.p,...a.m.prev])p.x+=.002;
      updateAcceptedDense(a);
      state.clock+=1/24;
    }
    const before=snapshot(),r=run();
    assert.equal(r.status,'resolved',JSON.stringify(r));
    assert.deepEqual(snapshot(),before);
    assert.equal(r.skinTopologyReused,i!==0);
    assert.equal(r.after.contact.violations,0);
    assert.equal(r.unresolvedJ,0);
    assert.ok(Math.abs(drawn.at(-1)[0].x-drawn[0][0].x-.002*i)<1e-6);
    samples.push({ms:r.elapsedMs,solveMs:r.solveMs,acceptedFaces:r.acceptedFaces,authoredFaces:r.authoredFaces,
      before:r.before.contact,after:r.after.contact,unresolvedJ:r.unresolvedJ});
  }
  console.log('MEASURE',JSON.stringify({material:samples}));
});

test('private replay refines selected keyframes, reuses a held exposure and rejects changed camera identity',async()=>{
  const {captureReplay}=await import('../web/capture_replay.js');
  const {createHash}=await import('node:crypto');
  const {sim,room,matrix,drawn,state}=fixture();
  const p=new Float64Array([0,4,0, 4,2,0, 8,.1,0]);
  const guide={id:7,m:3,p,prev:p.slice(),radius:[.12,.12,.12],len:[0,Math.hypot(4,2),Math.hypot(4,1.9)]};
  const geometry=new BufferGeometry();
  geometry.setAttribute('position',new BufferAttribute(new Float32Array(9),3));
  sim.hair={groups:[{on:true,it:{k:'HairBraid',o:{visible:true,geometry}},
    groom:{guides:[guide],render:()=>guide.p.slice()}}],contact:{project(){}}};
  let mounts=0,reads=0,restores=0,pose=[0];
  const body={captureSimulation:()=>({sim,matrix,locks:{}}),refreshPresentation(){},
    updateAsync:async()=>{mounts++;},checkpoint:()=>({pose:pose.slice()}),
    restoreCheckpoint(row){restores++;pose=row.pose;matrix.elements[12]=pose[0];}};
  room.prepareCapture=()=>{};
  for(const part of [room.quiltPhysics,room.textiles])Object.assign(part,{checkpoint:()=>({}),restoreCheckpoint(){}});
  const lens='rear',requestId='a'.repeat(32),portraitDigest='e'.repeat(64),blobs=new Map();
  const take=async frame=>{
    Object.assign(state,{clock:13.8+frame/24,roomRevision:'held',portraitDigest});
    pose=[.25+frame*.005];
    const physical=await capturePhysical({room,body,state,captureOnly:true,wall:2});
    const camera={lens,matrix:new Matrix4().toArray(),focus:2.5,fov:83,near:.012,far:35},capturedAt=110+frame/24;
    const raw=Buffer.from(JSON.stringify({version:1,physical,state,camera,capturedAt,requestId,frame}));
    const digest=createHash('sha256').update(raw).digest('hex');
    blobs.set('/physical/'+digest,raw);
    return {frame,digest,bytes:raw.length,roomRevision:'held',portraitDigest,clock:state.clock,capturedAt,sourceFrame:frame,camera};
  };
  const first=await take(0),second=await take(3);
  const frames=[first,{...first,frame:1},{...first,frame:2},second,
    {...second,frame:4,camera:{...second.camera,focus:5}}];
  const job={lens,portraitDigest,capturePhysical:{version:1,requestId,frames},rayKeyframes:[0,2,3,4]};
  const read=captureReplay({job,body,room,load:async path=>{reads++;return blobs.get(path);}});
  assert.equal((await read(0)).proof.reused,false);
  assert.equal((await read(1)).proof,undefined);
  assert.equal((await read(2)).proof.reused,true);
  const update=await read(3);
  assert.equal(update.proof.clock,second.clock);
  assert.equal(update.proof.reused,false);
  assert.equal(matrix.elements[12],.265);
  await assert.rejects(read(4),/held shutter identity/);
  assert.deepEqual([mounts,reads,restores,drawn.length],[1,2,2,2]);
});

test('moving keyframes preserve intermediate shutter, corrected drape, holds and exact right endpoint',async()=>{
  const {captureReplay}=await import('../web/capture_replay.js');
  const {createHash}=await import('node:crypto');
  const {sim,room,matrix,drawn,state,a}=fixture();
  const p=new Float64Array([0,4,0,4,2,0,8,.1,0]);
  const guide={id:7,m:3,p:p.slice(),prev:p.slice(),radius:[.12,.12,.12],len:[0,Math.hypot(4,2),Math.hypot(4,1.9)]};
  const geometry=new BufferGeometry();
  geometry.setAttribute('position',new BufferAttribute(new Float32Array(9),3));
  sim.hair={groups:[{on:true,it:{k:'HairBraid',o:{visible:true,geometry}},
    groom:{guides:[guide],render:()=>guide.p.slice()}}],contact:{project(){}}};
  const initial=[...a.m.p,...a.m.prev].map(v=>v.clone());
  const restored=[];
  let pose;
  const body={captureSimulation:()=>({sim,matrix,locks:{}}),refreshPresentation(){},
    async updateAsync(){},checkpoint:()=>({pose:pose.slice()}),
    restoreCheckpoint(row){
      pose=row.pose;restored.push(pose[0]);
      matrix.elements[12]=pose[0];
      [...a.m.p,...a.m.prev].forEach((v,i)=>{v.copy(initial[i]);v.x+=pose[1];});
      updateAcceptedDense(a);
      guide.p.set(p);guide.prev.set(p);
    }};
  room.prepareCapture=()=>{};
  for(const part of [room.quiltPhysics,room.textiles])Object.assign(part,{checkpoint:()=>({}),restoreCheckpoint(){}});
  const lens='rear',requestId='a'.repeat(32),portraitDigest='b'.repeat(64),blobs=new Map();
  const take=async(frame,clock,x,shift,request=requestId,view=lens)=>{
    Object.assign(state,{clock,roomRevision:'moving',portraitDigest});
    pose=[x,shift];
    const physical=await capturePhysical({room,body,state,captureOnly:true,wall:2});
    const camera={lens:view,matrix:new Matrix4().makeTranslation(x,2,3).toArray(),focus:2.5,fov:83,near:.012,far:35};
    const capturedAt=120+frame/24;
    const raw=Buffer.from(JSON.stringify({version:1,physical,state,camera,capturedAt,requestId:request,frame}));
    const digest=createHash('sha256').update(raw).digest('hex');
    blobs.set('/physical/'+digest,raw);
    return {frame,digest,bytes:raw.length,roomRevision:'moving',portraitDigest,clock,capturedAt,sourceFrame:frame,camera};
  };
  const first=await take(0,3,.25,0),middle=await take(1,3.05,.31,.031),last=await take(3,3.2,.28,.01);
  const frames=[first,middle,{...middle,frame:2},last];
  const job={lens,portraitDigest,capturePhysical:{version:1,requestId,frames},rayKeyframes:[0,3]};
  const read=captureReplay({job,body,room,load:async path=>blobs.get(path)});
  const start=await read(0),mid=await read(1);
  assert.equal(mid.interpolation,'interpolated');
  assert.equal(mid.proof,undefined);
  assert.equal(mid.state.clock,middle.clock);
  assert.deepEqual(mid.camera,middle.camera);
  assert.equal(matrix.elements[12],.31);
  assert.ok(drawn.at(-1).every((v,i)=>Math.abs(v.x-drawn[0][i].x-.031)<1e-7));
  assert.deepEqual((await read(2)).camera,middle.camera);
  assert.equal(drawn.length,3);
  const end=await read(3);
  assert.deepEqual(restored,[.25,.28,.31,.28]);
  assert.deepEqual(drawn.at(-1),drawn[1]);
  assert.equal(end.proof.digest,last.digest);
  assert.notEqual(start.proof.digest,end.proof.digest);
  assert.equal(end.proof.reused,false);
  assert.equal(end.proof.material.interpolatedSources,1);
  assert.equal(end.proof.material.retainedSources,0);
  assert.equal(end.proof.material.anchor.points.length,1);
  assert.equal(JSON.parse(JSON.stringify(end.proof)).material.anchor,undefined);
  if(process.env.ROOM_CAPTURE_MEASURE==='1')console.log('MEASURE',JSON.stringify({moving:{
    authoredFaces:start.proof.material.authoredFaces,acceptedFaces:start.proof.material.acceptedFaces,
    firstMs:start.proof.refinementMs,secondMs:end.proof.refinementMs,
    lookaheadMs:end.proof.material.lookaheadMs,interpolationMs:end.proof.material.interpolationMs,
    interpolated:end.proof.material.interpolatedSources,retained:end.proof.material.retainedSources}}));

  // A new owner request can bind the same rig, never the previous camera.
  const other='c'.repeat(32),front=await take(0,4,.6,.01,other,'front');
  const options={retainedOnly:true,ownerManifest:{version:1,requestId:other,frames:[front]}};
  const owner=await read(0,options);
  assert.equal(owner.proof.requestId,other);
  assert.equal(owner.proof.digest,front.digest);
  assert.deepEqual(owner.camera,front.camera);
  const ownerProof=(await read(0,{ownerManifest:options.ownerManifest})).proof;
  assert.equal(ownerProof.status,'resolved');
  const previous=restored.length;
  assert.equal((await read(0,options)).proof.status,'incomplete');
  assert.equal(restored.length,previous+1);
  options.ownerManifest.requestId=requestId;
  await assert.rejects(read(0,options),/held shutter identity/);
});

test('interpolation rejects a changed cut, extrapolation or energy increase without drawing or mutating history',()=>{
  const {sim,room,matrix,state,drawn,snapshot}=fixture();
  const body={captureSimulation:()=>({sim,matrix})},ctx={body,room,state};
  const material=refineCaptureMaterial({...ctx,videoAnchor:true});
  assert.equal(material.status,'resolved');
  const before=snapshot(),left=material.anchor,right=structuredClone(left);
  const sample=t=>refineCaptureMaterial({...ctx,between:{left,right,t}});
  for(const t of [0,1,-.25,1.25])assert.equal(sample(t).status,'discontinuity');
  right.rows[0].faces[0]++;
  assert.equal(sample(.5).status,'discontinuity');
  right.rows[0].faces[0]--;
  for(let j=1;j<right.rows[0].delta.length;j+=3)right.rows[0].delta[j]-=.00004;
  const quarter=sample(.25);
  assert.equal(quarter.status,'interpolated');
  assert.ok(Math.abs(quarter.articles[0].p[0].y-material.articles[0].p[0].y+.00001)<1e-12);
  for(let j=1;j<right.rows[0].delta.length;j+=3)right.rows[0].delta[j]+=.05;
  assert.equal(sample(.5).status,'rejected');
  assert.equal(drawn.length,1);
  assert.deepEqual(snapshot(),before);
});
