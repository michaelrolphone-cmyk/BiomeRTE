import {test} from 'node:test';import assert from 'node:assert/strict';import * as T from 'three';import {buildBody} from '../web/body.js';import {loadRig} from '../train_movement.mjs';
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
function visit({o,id},op){
  const g=o.geometry,idx=g.index?.array,n=g.attributes.position.count
  const v=Array.from({length:n},(_,i)=>o.getVertexPosition(i,new Vector3()).applyMatrix4(o.matrixWorld))
  const end=Math.min(g.drawRange.start+g.drawRange.count,idx?.length??n)
  for(let i=g.drawRange.start;i<end;i+=3){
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
function crossings(sim,clothOnly){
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
  for(const it of visible.filter(it=>it.cloth&&(!clothOnly||clothOnly.includes(it)))){
    const g=it.o.geometry;
    original+=g.userData.garmentPattern.length;
    rendered+=g.index.count;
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
    });
  }
  
  return {errors,original:original/3,rendered:rendered/3};
}


test('open lower garment contact is coherent on the actual enrolled rig', {skip:!process.env.PORTRAIT_PACK}, async()=>{
 const cases=[
 ['blue-tight','Custom~LagoonCropSkirt~CourtTennisSkirt',{wholeAxes:{'Custom~LagoonCropSkirt~CourtTennisSkirt':{length:.7}},bottomAxes:{CourtTennisSkirt:{width:.5}}}],
 ['blue-default','CourtTennisSkirt',{}],
 ['blue-free','CourtTennisSkirt',{bodyAnchoring:false}],
 ['actual','Custom~Ivory~PicnicTeeSkirt',{whole:{'Custom~Ivory~PicnicTeeSkirt':.8},topAxes:{Ivory:{length:.5}},bottomAxes:{PicnicTeeSkirt:{width:.5}}}],
 ['shorts','CitrusTankShorts',{}],['jeans','HarborTankJeans',{}]
 ];
 const {gltf,kit,physics}=await loadRig(process.env.PORTRAIT_PACK);let sim;
 class Observed extends kit.Mechanics{constructor(...a){super(...a);sim=this;}}
 const scene=new T.Scene(),body=buildBody(scene);await body.loadPortrait(gltf,physics,{...kit,Mechanics:Observed});let clock=1;
 for(const [name,outfit,fit] of cases){
  for(let j=0;j<12;j++)await body.update({outfit,silk:true,posture:'standing',action:'wait',wardrobeFitScales:fit},clock+=1/30);
  let skirt;scene.traverse(m=>{if(m.name==='Pleated overskirt'&&m.visible)skirt=m;});
  const rows=[];
  if(skirt){const item={o:skirt,id:'open-skirt',cloth:true};sim.list.push(item);rows.push(item);}
  else rows.push(...sim.list.filter(it=>it.cloth&&it.o.visible&&['Lime','DarkPants','Shorts','Trousers','Band'].includes(it.k)));
  const result=crossings(sim,rows);if(skirt)sim.list.pop();
  const edges=rows.map(it=>{const g=it.o.geometry,p=g.attributes.position.array,ix=g.userData.garmentPattern??g.index.array;let peak=0;for(let k=0;k<ix.length;k+=3)for(let e=0;e<3;e++){const a=3*ix[k+e],b=3*ix[k+(e+1)%3];peak=Math.max(peak,Math.hypot(p[a]-p[b],p[a+1]-p[b+1],p[a+2]-p[b+2]));}return peak;});
  console.log(JSON.stringify({name,result,edges}));
  if(skirt){assert.equal(result.errors,0,name);assert.equal(result.original,result.rendered,name);}
 }
});
