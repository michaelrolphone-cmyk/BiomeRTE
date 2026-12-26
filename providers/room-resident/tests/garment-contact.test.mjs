import {test} from 'node:test';
import assert from 'node:assert/strict';
import * as T from 'three';
import {garmentBarrier} from '../web/garments.js';
import {garmentCorners} from '../web/film.js';
import {buildBody} from '../web/body.js';
import {loadRig} from '../train_movement.mjs';

function fixture(kind='Surface'){
  const box=new T.BoxGeometry(.09,.09,.09,10,10,10);
  const body={o:new T.Mesh(box),k:kind};
  const n=box.attributes.position.count;
  const B=new Float32Array(n*12);
  for(let i=0;i<n;i++)for(let j=0;j<3;j++)
    B[i*12+j]=box.attributes.position.array[3*i+j]/.0024;
  const cloth=new T.PlaneGeometry(.04,.04,6,6);
  const p=cloth.attributes.position;
  const item={o:new T.Mesh(cloth),cloth:true,freeWorld:new Float32Array(p.array.length)};
  const sim={fabric:{base:[[body,n]],B},list:[item,body],contact15:{}};
  const barrier=garmentBarrier(sim);
  function solve(z,sheet){
    barrier.restore();
    for(let i=0;i<p.count;i++)p.setZ(i,z);
    item.freeWorld.set(p.array.map(x=>x/.0024));
    barrier(sheet?new Map([[item,sheet]]):new Map());
  }
  function moveArm(z,x=0,contactFit=false){
    for(let i=0;i<n;i++){
      B[12*i]=(box.attributes.position.getX(i)+x)/.0024;
      B[12*i+2]=(box.attributes.position.getZ(i)+z)/.0024;
    }
    barrier.restore();
    for(let i=0;i<p.count;i++)p.setZ(i,0);
    item.freeWorld.set(p.array.map(x=>x/.0024));
    barrier(new Map(),contactFit);
  }
  return {p,sim,item,cloth,solve,barrier,moveArm};
}

test('an approaching arm carries a stationary panel on its entry side before grip',()=>{
  for(const sign of [-1,1])for(const path of [[.067],[.025],[-.030,0,.028,.067]]){
    const {p,sim,item,cloth,moveArm}=fixture('Arms');
    sim.contact15.reaching=true;
    const count=cloth.index.count;
    moveArm(-sign*.067);
    for(const z of path){
      moveArm(sign*z);
      assert.equal(cloth.index.count,count,'preserve the full panel');
      for(let i=0;i<p.count;i++){
        assert.ok(sign*p.getZ(i)>=z+.045-1e-6,JSON.stringify({sign,z,i,point:p.getZ(i),path}));
        assert.ok(Math.abs(item.freeWorld[i*3+2]*.0024-p.getZ(i))<1e-6);
      }
    }
  }
});

test('arm sweep ignores a near miss, receding skin and reset history',()=>{
  for(const x of [0,.08]){
    const {p,barrier,moveArm}=fixture('Arms');
    moveArm(-.067,x);
    if(!x)barrier.reset();
    moveArm(.067,x,true);
    moveArm(.09,x,true);
    for(let i=0;i<p.count;i++)assert.equal(p.getZ(i),0);
  }
});

test('push fabric outside the posed skin and keep the complete panel, bindings and bounds',()=>{
  const {p,item,cloth,solve}=fixture();
  const ix=cloth.index.array.slice();
  cloth.computeBoundingSphere();
  solve(.037);
  for(let i=0;i<p.count;i++){
    assert.ok(p.getZ(i)>.045);
    assert.ok(Math.abs(item.freeWorld[i*3+2]*.0024-p.getZ(i))<1e-6);
  }
  assert.equal(cloth.boundingSphere,null);
  assert.deepEqual(cloth.index.array,ix);
  assert.equal(cloth.index.count,ix.length);
  solve(.08);
  for(let i=0;i<p.count;i++)assert.ok(Math.abs(p.getZ(i)-.08)<1e-6);
});

test('a rapid grab and a handoff stop on the entry side even when both endpoints are clear',()=>{
  for(const handoff of [false,true]){
    const {p,sim,solve,barrier}=fixture();
    solve(.06);
    if(!handoff)sim.contact15.pointer={};
    const sheet=handoff&&{p:p.array.slice(),v:new Float32Array(p.array.length).fill(-1)};
    solve(-.06,sheet);
    for(let i=0;i<p.count;i++){
      assert.ok(p.getZ(i)>.045);
      if(sheet){
        assert.equal(sheet.p[3*i+2],p.getZ(i));
        assert.equal(sheet.v[3*i+2],0);
      }
    }
    barrier.reset();
    solve(-.06);
    assert.ok(p.getZ(0)<-.045);
  }
});

test('dragging against a surface redirects tangential motion without tunneling',()=>{
  const {solve,barrier}=fixture();
  solve(.06);
  const unit=.0024,from=new T.Vector3(0,0,.06/unit);
  const straight=new T.Vector3(0,0,-.06/unit);
  barrier.slide(from,straight);
  assert.ok(straight.z*unit>=.04,'normal pull cannot cross the body');
  const diagonal=new T.Vector3(0,.03/unit,-.01/unit);
  barrier.slide(from,diagonal);
  assert.ok(diagonal.y*unit>.02,'tangent component must continue after contact');
  assert.ok(diagonal.z*unit>=.04,'tangent pull must remain on the exterior');
  const repeat=new T.Vector3(0,.03/unit,-.01/unit);
  barrier.slide(from,repeat);
  assert.ok(repeat.distanceTo(diagonal)<1e-9,'stationary input must not drift');
});

test('recording preserves the original corner order across a moving contact seam',()=>{
  const g=new T.PlaneGeometry(1,1);
  const p=g.attributes.position.array;
  g.userData.garmentPattern=g.index.array;
  const initial=garmentCorners(g,p,3,true);
  g.userData.sourceTriangles=new Int32Array([1]);
  g.index.count=3;
  const changed=garmentCorners(g,p,3,true);
  assert.equal(changed.length,initial.length);
  assert.deepEqual(changed.slice(9),initial.slice(9));
  assert.deepEqual(changed.slice(0,3),changed.slice(6,9));
  assert.deepEqual(garmentCorners(g,p,3),initial);
});

// Independent oracle on the final posed triangles. No model ships with this
// test. Only use PORTRAIT_PACK with the owner's trusted executable rig.
const {Vector3}=T;
const e1=new Vector3(),e2=new Vector3(),p=new Vector3(),q=new Vector3(),d=new Vector3(),t=new Vector3()
// Moller-Trumbore on open segment; double-sided, ignore coplanar/edge-only contact.
function pierces(u,v,[a,b,c]){
  e1.subVectors(b,a); e2.subVectors(c,a); d.subVectors(v,u)
  p.crossVectors(d,e2)
  const det=e1.dot(p)
  if(Math.abs(det)<1e-18)return false
  t.subVectors(u,a)
  const r=t.dot(p)/det
  if(r<-1e-10||r>1+1e-10)return false
  q.crossVectors(t,e1)
  const s=d.dot(q)/det
  if(s<-1e-10||r+s>1+1e-10)return false
  const h=e2.dot(q)/det
  return h>1e-8&&h<1-1e-8
}
const crosses=([a,b,c],other)=>pierces(a,b,other)||pierces(b,c,other)||pierces(c,a,other)
const cell=.013
const code=(i,j,k)=>i+4096*(j+4096*k)
function visit({o,id},op,full=false){
  const g=o.geometry,idx=full&&g.userData.garmentPattern?g.userData.garmentPattern:g.index?.array,n=g.attributes.position.count
  const v=Array.from({length:n},(_,i)=>o.getVertexPosition(i,new Vector3()).applyMatrix4(o.matrixWorld))
  const end=full?(idx?.length??n):Math.min(g.drawRange.start+g.drawRange.count,idx?.length??n)
  for(let i=full?0:g.drawRange.start;i<end;i+=3){
    const a=v[idx?.[i]??i],b=v[idx?.[i+1]??i+1],c=v[idx?.[i+2]??i+2]
    const x=Math.min(a.x,b.x,c.x),y=Math.min(a.y,b.y,c.y),z=Math.min(a.z,b.z,c.z)
    const X=Math.max(a.x,b.x,c.x),Y=Math.max(a.y,b.y,c.y),Z=Math.max(a.z,b.z,c.z)
    if(!Number.isFinite(x+y+z+X+Y+Z))throw Error('non-finite geometry in '+id)
    const tri={x,y,z,X,Y,Z,id,i:i/3,v:[a,b,c],seen:null}
    for(let I=Math.floor(x/cell);I<=Math.floor(X/cell);I++)
    for(let J=Math.floor(y/cell);J<=Math.floor(Y/cell);J++)
    for(let K=Math.floor(z/cell);K<=Math.floor(Z/cell);K++)op(code(I,J,K),tri)
  }
}
function crossings(sim,{full=false,check=true}={}){
  sim.root.updateMatrixWorld(true);
  sim.skel.update();
  const hash=new Map();
  const visible=sim.list.filter(it=>it.o.visible);
  for(const it of visible){
    if(!/^(Surface|Arms|Skin[LR]|Covered[LR]|Foundation)$/.test(it.k)||/^(Arms|Surface)_solid/.test(it.id))continue;
    visit(it,(key,b)=>{
      if(!hash.has(key))hash.set(key,[]);
      hash.get(key).push(b);
    });
  }
  let errors=0,original=0,rendered=0;
  for(const it of visible.filter(it=>it.cloth)){
    const g=it.o.geometry;
    original+=g.userData.garmentPattern.length;
    rendered+=full?g.userData.garmentPattern.length:g.index.count;
    assert.ok(g.index.count>0,it.id);
    visit(it,(key,a)=>{
      const bucket=hash.get(key);
      if(!bucket)return;
      for(const b of bucket){
        if(b.seen===a)continue;
        b.seen=a;
        if(a.X<b.x||a.x>b.X||a.Y<b.y||a.y>b.Y||a.Z<b.z||a.z>b.Z)continue;
        if(crosses(a.v,b.v)||crosses(b.v,a.v))errors++;
      }
    },full);
  }
  if(check){if(original===0)assert.equal(rendered,0,'unselected garment unexpectedly rendered');
  else assert.ok(rendered>.95*original,'lost exterior fabric');}
  return {errors,original:original/3,rendered:rendered/3};
}

test('posed clothing clears the skin and liner in every enrolled outfit',
  {skip:!process.env.PORTRAIT_PACK},async t=>{
    const {gltf,physics,kit}=await loadRig(process.env.PORTRAIT_PACK);
    const body=buildBody(new T.Scene());
    let sim,clock=1;
    class Observed extends kit.Mechanics{
      constructor(...args){super(...args);sim=this}
    }
    await body.loadPortrait(gltf,physics,{...kit,Mechanics:Observed});
    const states=Object.keys(kit.wardrobe).map(outfit=>({outfit,action:'wait'}));
    states.push({outfit:'Pink',action:'walk',moving:true,z:.23,distance:.23,progress:.5,
      walkSegment:{length:1.84,travel:.23}},
      ...[.48,.55,.72].map(progress=>({outfit:'Pink',action:'change',target:'Stripe',progress})));
    for(const state of states){
      body.update({...state,silk:true},clock+=1/30);
      const result=crossings(sim);
      t.diagnostic(JSON.stringify({state,result}));
      assert.equal(result.errors,0);
    }
  });


// Long manual adjustments must move a real, originally picked cloth
// material point a foot where the garment geometry can accommodate it,
// without skin intersections or losing the rendered pattern.
test('foot-scale trouser hem and sleeve adjustment preserves physical contact',
  {skip:!process.env.PORTRAIT_PACK},async t=>{
    for(const [outfit,x,y,amount,want] of [['Pink',.12,.12,.72,.30],['Blush',.18,.91,.42,.28],['Blush',.18,.91,.7,.28]]){
      const {gltf,physics,kit}=await loadRig(process.env.PORTRAIT_PACK);
      const scene=new T.Scene(),body=buildBody(scene);let picked,clock=1;
      await body.loadPortrait(gltf,physics,{...kit,materialPoint(sim,item,group,hit){
        picked={sim,item,group,hit};return kit.materialPoint(sim,item,group,hit);
      }});
      const step=()=>{body.update({outfit,silk:true,action:'wait',x:0,z:0},clock+=1/30);scene.updateMatrixWorld(true)};
      for(let i=0;i<8;i++)step();
      const camera=new T.PerspectiveCamera(43,1,.02,12);camera.position.set(0,.9,2.2);camera.lookAt(0,.83,0);camera.updateMatrixWorld();
      const aim=new T.Vector3(x,y,.12).project(camera);
      const send=(phase,ay)=>body.fabric({id:1,phase,x:aim.x,y:ay,width:512,height:512},camera);
      assert.ok(send('start',aim.y));
      const {sim,item,group,hit}=picked,{a,b,c}=hit.face;
      const point=()=>T.Triangle.getInterpolatedAttribute(item.o.geometry.attributes.position,a,b,c,hit.barycoord,new T.Vector3()).applyMatrix4(item.o.matrixWorld);
      const start=point(),original=item.o.geometry.userData.garmentPattern?.length??item.o.geometry.index.count;
      let peak=0,retained=1;
      for(let i=1;i<=24;i++){
        assert.ok(send('move',aim.y+amount*Math.min(1,i/12)));step();
        peak=Math.max(peak,point().distanceTo(start));
        retained=Math.min(retained,item.o.geometry.index.count/original);
        if(i===12||i===24)assert.equal(crossings(sim).errors,0,'triangle contact during active long pull');
      }
      assert.ok(send('end',aim.y+amount));for(let i=0;i<8;i++)step();
      assert.equal(crossings(sim).errors,0,'triangle contact after release');
      t.diagnostic(JSON.stringify({outfit,group,amount,peak,retained}));
      assert.ok(peak>=want,'long loose fabric pull was artificially constrained');
      assert.ok(retained>.95,'strong grip lost exterior fabric');
    }
  });

test('indoor still air retains stable visible contact without suppressing future environmental airflow',
  {skip:!process.env.PORTRAIT_PACK},async t=>{
    const {environmentWind}=await import('../web/body.js');
    assert.equal(environmentWind({}),0);
    assert.equal(environmentWind({environmentAirflow:{wind:.8}}),.8);
    const {gltf,physics,kit}=await loadRig(process.env.PORTRAIT_PACK);
    const body=buildBody(new T.Scene());let sim,clock=1;
    class Observed extends kit.Mechanics{constructor(...args){super(...args);sim=this}}
    await body.loadPortrait(gltf,physics,{...kit,Mechanics:Observed});
    const prev=new Map(),stats=new Map();
    for(let frame=0;frame<75;frame++){
      body.update({outfit:'Custom~Ivory~Short',silk:true,action:'wait',x:0,z:0},clock+=1/30);
      assert.equal(sim.fabric.wind,0);
      for(const it of sim.list.filter(v=>v.cloth&&v.o.visible)){
        const g=it.o.geometry,ar=g.attributes.position.array;
        const current=new Set(g.index.array.slice(0,g.index.count));
        const before=prev.get(it.id);
        if(frame>=25&&before){
          let sum=0,count=0,peak=0;
          for(const k of current)if(before.visible.has(k)){
            const i=k*3,m=Math.hypot(ar[i]-before.ar[i],ar[i+1]-before.ar[i+1],ar[i+2]-before.ar[i+2])*1000;
            sum+=m*m;count++;peak=Math.max(peak,m);
          }
          const rms=Math.sqrt(sum/Math.max(1,count));
          const s=stats.get(it.id)??{sum:0,n:0,max:0,peak:0,retained:1};
          s.sum+=rms;s.n++;s.max=Math.max(s.max,rms);s.peak=Math.max(s.peak,peak);
          s.retained=Math.min(s.retained,g.index.count/g.userData.garmentPattern.length);
          stats.set(it.id,s);
        }
        prev.set(it.id,{ar:ar.slice(),visible:current});
      }
      if(frame===30||frame===74)assert.equal(crossings(sim).errors,0);
    }
    assert.ok(stats.size>=3);
    for(const [id,s] of stats){
      t.diagnostic(JSON.stringify({id,mean:s.sum/s.n,max:s.max,peak:s.peak,retained:s.retained}));
      assert.ok(s.sum/s.n<1,'visible cloth still fluttering');
      assert.ok(s.max<1.5,'visible frame-to-frame cloth jump');
      assert.ok(s.peak<60,'contact side reversal');
      assert.ok(s.retained>.95,'lost exterior fabric');
    }
  });

test('scaled native garments retain collision-safe exterior geometry',
  {skip:!process.env.PORTRAIT_PACK},async t=>{
    const {gltf,physics,kit}=await loadRig(process.env.PORTRAIT_PACK);
    const body=buildBody(new T.Scene());let sim,clock=1;
    class Observed extends kit.Mechanics{constructor(...args){super(...args);sim=this}}
    await body.loadPortrait(gltf,physics,{...kit,Mechanics:Observed});
    for(const [outfit,scales] of [
      ['HarborTankJeans',{top:{HarborTankJeans:1.2},bottom:{HarborTankJeans:.9}}],
      ['OatmealSweaterJeans',{top:{OatmealSweaterJeans:1.2},bottom:{OatmealSweaterJeans:1.1}}],
      ['SprintTrackSet',{top:{SprintTrackSet:1.2},bottom:{SprintTrackSet:.95}}],
      ['EclipseGymLeotard',{whole:{EclipseGymLeotard:1.15}}]
    ]){
      for(let i=0;i<12;i++)body.update({outfit,silk:true,action:'wait',wardrobeFitScales:scales,posture:'standing'},clock+=1/30);
      const result=crossings(sim);t.diagnostic(JSON.stringify({outfit,result}));
      assert.equal(result.errors,0,outfit+' skin intersections');
    }
  });

test('undersized real native fabric stays contiguous and exterior',{skip:!process.env.PORTRAIT_PACK},async t=>{
 const {gltf,physics,kit}=await loadRig(process.env.PORTRAIT_PACK);
 const body=buildBody(new T.Scene());let sim,clock=1;
 class Observed extends kit.Mechanics{constructor(...args){super(...args);sim=this}}
 await body.loadPortrait(gltf,physics,{...kit,Mechanics:Observed});
 function metrics(){
  const result=crossings(sim),full=crossings(sim,{full:true,check:false});
  let total=0,nearZero=0,long=0,edges=0,ratioTotal=0,maxRatio=0,maxLongMM=0,longMM=0;
  for(const it of sim.list.filter(i=>i.cloth&&i.o.visible)){
   const g=it.o.geometry,pos=g.attributes.position.array,src=it.fitOriginalSource||it.source,ix=g.userData.garmentPattern??g.index.array;
   if(!src||src.length!==pos.length)continue;
   const dist=(p,a,b)=>Math.hypot(p[a*3]-p[b*3],p[a*3+1]-p[b*3+1],p[a*3+2]-p[b*3+2]);
   for(let i=0;i<ix.length;i+=3){const q=[ix[i],ix[i+1],ix[i+2]];total++;for(let j=0;j<3;j++){
    const a=q[j],b=q[(j+1)%3],orig=dist(src,a,b);if(orig<1e-6)continue;const r=dist(pos,a,b)/orig;
    ratioTotal+=r;edges++;maxRatio=Math.max(maxRatio,r);if(r<.08)nearZero++;if(r>5){long++;const mm=dist(pos,a,b)*1000;maxLongMM=Math.max(maxLongMM,mm);if(mm>20)longMM++;}
   }}
  }
  return {...result,fullIntersections:full.errors,retention:result.rendered/result.original,edges,meanEdge:ratioTotal/edges,clumped:nearZero/edges,long:long/edges,maxRatio,maxLongMM,longMM};
 }
 for(const [outfit,scales] of [
  ['Custom~Ivory~PicnicTeeSkirt',{whole:{'Custom~Ivory~PicnicTeeSkirt':.8}}],
  ['HarborTankJeans',{whole:{HarborTankJeans:.55}}],
  ['OatmealSweaterJeans',{whole:{OatmealSweaterJeans:.6}}],
  ['SprintTrackSet',{whole:{SprintTrackSet:.55}}],
  ['EclipseGymLeotard',{whole:{EclipseGymLeotard:.35}}],
  ['OatmealSweaterJeans',{topAxes:{OatmealSweaterJeans:{width:.6,length:1.35,depth:.7}}}]
 ]){
  for(let i=0;i<6;i++)body.update({outfit,silk:true,action:'wait',posture:'standing'},clock+=1/30);
  let nativeBefore;sim.garmentContactObserver=()=>{nativeBefore=crossings(sim,{full:true,check:false}).errors;};body.update({outfit,silk:true,action:"wait",posture:"standing"},clock+=1/30);sim.garmentContactObserver=null;const before=metrics();before.nativeIntersections=nativeBefore;
  for(let i=0;i<15;i++)body.update({outfit,silk:true,action:'wait',wardrobeFitScales:scales,posture:'standing'},clock+=1/30);
  let nativeAfter;sim.garmentContactObserver=()=>{nativeAfter=crossings(sim,{full:true,check:false}).errors;};body.update({outfit,silk:true,action:"wait",wardrobeFitScales:scales,posture:"standing"},clock+=1/30);sim.garmentContactObserver=null;const after=metrics();after.nativeIntersections=nativeAfter;t.diagnostic(JSON.stringify({outfit,before,after}));assert.equal(after.errors,0);assert.ok(after.retention>=before.retention,'new visible topology loss');assert.ok(after.fullIntersections<=before.fullIntersections,'new full-topology skin intersections');assert.ok(after.nativeIntersections<before.nativeIntersections,'native contact convergence not improved');assert.ok(after.clumped<.005&&after.long<.01,'material collapse');
 }
});

test('anchor on/off both use actual skin contact under independent extreme scales',
  {skip:!process.env.PORTRAIT_PACK},async t=>{
    const {gltf,physics,kit}=await loadRig(process.env.PORTRAIT_PACK);
    const body=buildBody(new T.Scene());let sim,clock=1;
    class Observed extends kit.Mechanics{constructor(...args){super(...args);sim=this}}
    await body.loadPortrait(gltf,physics,{...kit,Mechanics:Observed});
    for(const [outfit,scales] of [
      ['Custom~Ivory~PicnicTeeSkirt',{whole:{'Custom~Ivory~PicnicTeeSkirt':.8}}],
      ['OatmealSweaterJeans',{topAxes:{OatmealSweaterJeans:{width:.6,length:1.35,depth:.7}}}],
      ['EclipseGymLeotard',{whole:{EclipseGymLeotard:.2}}],
      ['HarborTankJeans',{top:{HarborTankJeans:.25},bottom:{HarborTankJeans:2.25}}]
    ]){
      let initial=null;
      for(const anchored of [true,false,true]){
        const fit={...scales,bodyAnchoring:anchored};
        for(let i=0;i<15;i++)body.update({outfit,silk:true,action:'wait',wardrobeFitScales:fit,posture:'standing'},clock+=1/30);
        const result=crossings(sim,{check:false}),full=crossings(sim,{full:true,check:false});
        const geometry=sim.list.filter(p=>p.cloth&&p.o.visible).map(p=>p.o.geometry.attributes.position.array.slice());
        t.diagnostic(JSON.stringify({outfit,anchored,result,fullIntersections:full.errors,retained:result.rendered/result.original}));
        assert.equal(result.errors,0,outfit+' visible penetration');
        if(anchored&&initial===null)initial=geometry;
        else if(!anchored)assert.ok(geometry.some((p,i)=>p.some((v,j)=>Math.abs(v-initial[i][j])>1e-4)),'actual anchor toggle did not change geometry');
      }
    }
  });

test('extended open top and independently sized skirt use actual skin collision with both anchor settings',
 {skip:!process.env.PORTRAIT_PACK},async t=>{
  const {gltf,physics,kit}=await loadRig(process.env.PORTRAIT_PACK);
  const body=buildBody(new T.Scene());let sim,clock=1;
  class Observed extends kit.Mechanics{constructor(...args){super(...args);sim=this}}
  await body.loadPortrait(gltf,physics,{...kit,Mechanics:Observed});
  const outfit='Custom~OrchidCropJeans~CourtTennisSkirt';
  const step=fit=>body.update({outfit,silk:true,posture:'standing',action:'wait',wardrobeFitScales:fit},clock+=1/30);
  for(const [name,fit] of [
   ['normal',{}],
   ['pure length anchored',{topAxes:{OrchidCropJeans:{length:2}},bottomAxes:{CourtTennisSkirt:{length:2}},bodyAnchoring:true}],
   ['same off',{topAxes:{OrchidCropJeans:{length:2}},bottomAxes:{CourtTennisSkirt:{length:2}},bodyAnchoring:false}],
   ['tight long owner',{topAxes:{OrchidCropJeans:{width:.5,length:2,depth:.5}},bottom:{CourtTennisSkirt:.8},bodyAnchoring:false}]
  ]){
   for(let i=0;i<20;i++)step(fit);
   const skirt=gltf.scene.getObjectByName('Pleated overskirt');
   assert.ok(skirt?.visible&&skirt.geometry.userData.garmentPattern);
   const entry={o:skirt,id:'actual-open-skirt',k:'Skirt',cloth:true};
   sim.list.push(entry);
   let rendered,full;
   try{rendered=crossings(sim,{check:false});full=crossings(sim,{full:true,check:false});}
   finally{sim.list.pop();}
   t.diagnostic(JSON.stringify({name,rendered,fullIntersections:full.errors,skirtOriginal:skirt.geometry.userData.garmentPattern.length/3,skirtRendered:skirt.geometry.index.count/3}));
   assert.equal(rendered.errors,0,name+' actual visible cloth penetrates skin');
   assert.ok(skirt.geometry.index.count>.98*skirt.geometry.userData.garmentPattern.length,'skirt visible topology lost');
  }
 });

test('dissipate contact jitter without pinning a free panel or suppressing airflow or a grab',()=>{
  const {sim,item,barrier,p}=fixture();
  const frame=z=>{
    barrier.restore();
    for(let i=0;i<p.count;i++)p.setZ(i,z);
    item.freeWorld.set(p.array.map(x=>x/.0024));
    barrier(new Map(),false,1/30);
    assert.ok(Math.abs(item.freeWorld[2]*.0024-p.getZ(0))<1e-6);
    return p.getZ(0);
  };
  frame(.08);
  for(let tick=0;tick<30;tick++){
    const z=frame(tick%2?.078:.082);
    assert.ok(Math.abs(z-.08)<.0007);
  }
  for(let tick=0;tick<45;tick++)frame(.084);
  assert.ok(Math.abs(p.getZ(0)-.084)<1e-6,'settles into a new drape');
  sim.fabric.wind=.55;
  assert.ok(Math.abs(frame(.081)-.081)<1e-6);
  sim.fabric.wind=0;
  sim.contact15.pointer={};
  assert.ok(Math.abs(frame(.078)-.078)<1e-6);
});

test('relative arm sweep transfers into native particles and does not replay on cached poses',()=>{
  const {barrier,moveArm}=fixture('Arms');
  const particle=new Float32Array(3),delta=new T.Vector3();
  moveArm(-.067);
  moveArm(.067);
  barrier.projectParticle(particle,0,delta,particle,true);
  assert.ok(delta.z*.0024>.112);
  moveArm(.067);
  delta.set(0,0,0);
  barrier.projectParticle(particle,0,delta,particle,true);
  assert.equal(delta.length(),0);
});

test('a sparse, fitted strap reach transfers contact to the top, then releases without skin crossings',
  {skip:!process.env.PORTRAIT_PACK},async t=>{
    const {gltf,physics,kit}=await loadRig(process.env.PORTRAIT_PACK);
    const body=buildBody(new T.Scene());
    let sim;
    class Observed extends kit.Mechanics{constructor(...args){super(...args);sim=this}}
    await body.loadPortrait(gltf,physics,{...kit,Mechanics:Observed});
    const outfit='Custom~LagoonCropSkirt~CitrusTankShorts';
    const state={outfit,action:'wait',silk:true,wardrobeFitScales:{whole:{[outfit]:.5}}};
    let held=0,peak=0,frames=0,activity=0;
    const prior=new Map();
    for(let f=0;f<96;f++){
      const reach=f>=64&&f<=80;
      body.update(reach?{...state,action:'adjust',actionId:'tug',target:'left_strap',progress:(f-64)/16}:state,1+f*.16);
      if(reach&&sim.contact15.holds?.R?.id==='tops')held++;
      if([63,68,70,73,77,80,95].includes(f)){
        const result=crossings(sim);
        assert.equal(result.errors,0,'arm/skin intersection at frame '+f);
      }
      if(f<24||f>=64)continue;
      for(const it of sim.list.filter(it=>it.cloth&&it.o.visible&&it.freeWorld)){
        const g=it.o.geometry,ar=g.attributes.position.array,prev=prior.get(it);
        const visible=new Set(g.index.array.subarray(0,g.index.count));
        if(prev){
          let sum=0,n=0;
          for(const k of visible)if(prev.visible.has(k)){
            const i=k*3,d=Math.hypot(ar[i]-prev.ar[i],ar[i+1]-prev.ar[i+1],ar[i+2]-prev.ar[i+2])*1000;
            sum+=d*d;peak=Math.max(peak,d);n++;
          }
          activity+=Math.sqrt(sum/n);frames++;
        }
        prior.set(it,{ar:ar.slice(),visible});
      }
    }
    t.diagnostic(JSON.stringify({held,peak,meanPanelRms:activity/frames}));
    assert.ok(held>0,'the moving hand must actually capture the upper garment');
    assert.ok(!sim.contact15.holds?.R,'release the grip');
    assert.ok(activity/frames<1.2,'idle motion over sparse frames');
    assert.ok(peak<60,'no visible side reversals');
  });
