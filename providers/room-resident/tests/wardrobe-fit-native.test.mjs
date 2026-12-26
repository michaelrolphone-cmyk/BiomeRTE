import {test} from 'node:test';
import assert from 'node:assert/strict';
import * as T from 'three';
import {loadRig} from '../train_movement.mjs';
import {buildBody} from '../web/body.js';
import {bakeVertices,garmentCorners,encode} from '../web/film.js';
import {createNativeFitSizer,outfitIdentities,outfitSlots,fitScales} from '../web/garments.js';
const path=process.env.PORTRAIT_PACK;
function area(mesh){
 const g=mesh.geometry,p=g.attributes.position,idx=g.index;
 const a=new T.Vector3(),b=new T.Vector3(),c=new T.Vector3(),u=new T.Vector3(),v=new T.Vector3();let sum=0;
 for(let i=0;i<(idx?.count??p.count);i+=3){
  a.fromBufferAttribute(p,idx?idx.getX(i):i);b.fromBufferAttribute(p,idx?idx.getX(i+1):i+1);c.fromBufferAttribute(p,idx?idx.getX(i+2):i+2);
  sum+=u.subVectors(b,a).cross(v.subVectors(c,a)).length()*.5;
 }
 return sum;
}
test('native rest constraints scale independently, no change to body or mass',{skip:!path},async()=>{
 const {gltf,kit,physics}=await loadRig(path);
 const sim=new kit.Mechanics(gltf.scene,kit.parts(gltf.scene),physics);
 const resize=createNativeFitSizer(sim,outfitIdentities,outfitSlots,it=>['Top','Ivory','BerryTop','Tee','Pullover'].includes(it.k)||it.labels.some(([x])=>x==='Studio jersey'));
 const visible=new Set([...kit.whole,'HairBraid',...kit.wardrobe.Pink]);for(const i of sim.list)i.o.visible=visible.has(i.k);
 sim.contact=true;sim.root.updateMatrixWorld(true);sim.skel.update();sim.integrate(1/30,true);sim.deform(true,false);
 const upper=sim.weave.upper.active,pants=sim.weave.pants.current,ur=upper.rest.slice(),ue=upper.edges.slice(),pd=pants.dist.slice(),pr=pants.P.slice(),mass=pants.mass.slice(),pose=sim.joints.Pelvis.position.toArray();
 assert.equal(resize({wardrobeFitScales:{top:{Pink:1.2},bottom:{Pink:.9}}},'Pink'),true);
 assert.ok(Math.abs(upper.edges[2]/ue[2]-1.2)<1e-5);assert.ok(Math.abs(pants.dist[2]/pd[2]-.9)<1e-5);
 assert.deepEqual(pants.mass,mass);assert.deepEqual(sim.joints.Pelvis.position.toArray(),pose);
 assert.notDeepEqual(upper.rest,ur);assert.notDeepEqual(pants.P,pr);
 assert.equal(resize({wardrobeFitScales:{top:{Pink:1.2},bottom:{Pink:.9}}},'Pink'),false);
 const composed={top:{Pink:1.2},bottom:{Pink:.9},whole:{Pink:1.1,'Custom~Pink~Short':.8}};
 assert.equal(resize({wardrobeFitScales:composed},'Pink'),true);
 assert.ok(Math.abs(upper.edges[2]/ue[2]-1.32)<1e-5);assert.ok(Math.abs(pants.dist[2]/pd[2]-.99)<1e-5);
 assert.equal(resize({},'Pink'),true);assert.deepEqual(upper.rest,ur);assert.deepEqual(pants.P,pr);assert.deepEqual(upper.edges,ue);assert.deepEqual(pants.dist,pd);
});
test('enrolled rig renders altered physical garment area and preserves all native layer geometry',{skip:!path},async()=>{
 const {gltf,kit,physics}=await loadRig(path);const body=buildBody(new T.Scene());await body.loadPortrait(gltf,physics,kit);
 const parts=kit.parts(gltf.scene);let clock=1;
 const step=(outfit,fit={})=>body.update({outfit,action:'wait',target:'',progress:0,silk:true,posture:'standing',wardrobeFitScales:fit},clock+=1/30);
 const getArea=key=>parts.filter(p=>p.k===key&&p.o.visible).reduce((s,p)=>s+area(p.o),0);
 for(const [outfit,keys,fit] of [
  ['HarborTankJeans',['Ivory','DarkPants'],{top:{HarborTankJeans:1.2},bottom:{HarborTankJeans:.9}}],
  ['OatmealSweaterJeans',['Pullover','DarkPants'],{top:{OatmealSweaterJeans:1.2},bottom:{OatmealSweaterJeans:1.1}}],
  ['SprintTrackSet',['Sport'],{top:{SprintTrackSet:1.2},bottom:{SprintTrackSet:.95}}],
  ['EclipseGymLeotard',['Swim'],{whole:{EclipseGymLeotard:1.15}}]
 ]){
  for(let i=0;i<5;i++)step(outfit);
  const before=keys.map(getArea);
  for(let i=0;i<10;i++)step(outfit,fit);
  const after=keys.map(getArea);
  console.log(outfit,before,after);
  for(const value of after)assert.ok(Number.isFinite(value)&&value>0);
  assert.ok(Math.abs(after[0]/before[0]-1)>.025,'first layer physical area did not change '+outfit);
  if(keys.length>1)assert.ok(Math.abs(after[1]/before[1]-1)>.015,'second layer physical area did not change '+outfit);
  for(const item of parts.filter(p=>keys.includes(p.k)&&p.o.visible))assert.ok(item.o.geometry.attributes.position.array.every(Number.isFinite),'nonfinite actual mesh');
 }
});

test('native scaled material geometry reaches Cycles packet without another scale transform',{skip:!path},async()=>{
 const {gltf,kit,physics}=await loadRig(path),scene=new T.Scene(),body=buildBody(scene);
 await body.loadPortrait(gltf,physics,kit);
 for(let i=0;i<12;i++)body.update({outfit:'HarborTankJeans',silk:true,action:'wait',wardrobeFitScales:{top:{HarborTankJeans:1.2},whole:{HarborTankJeans:1.1}}},1+i/30);
 scene.updateMatrixWorld(true);
 const item=kit.parts(gltf.scene).find(it=>it.k==='Ivory'&&it.o.visible),mesh=item.o;
 const part={id:0,mesh,name:'fixture scaled top',character:true,mat:mesh.material,group:null};
 const camera=new T.PerspectiveCamera(83,.6,.012,35);camera.updateMatrixWorld(true);
 const raw=Buffer.from(await (await encode(0,camera,1,{parts:[part],lights:[],video:false},'rear')).arrayBuffer());
 const start=4+raw.readUInt32LE(0),meta=JSON.parse(raw.toString('utf8',4,start)),m=meta.meshes[0];
 assert.ok(m.position,'native garment packet position');
 const expected=garmentCorners(mesh.geometry,bakeVertices(mesh).position,3,true);
 const actual=new Float32Array(raw.buffer.slice(raw.byteOffset+start+m.position[0],raw.byteOffset+start+m.position[0]+m.position[1]));
 assert.deepEqual(actual,expected);
 assert.deepEqual(m.matrix,mesh.matrixWorld.toArray());
});

test('look multiplier independent of shared articles and canonical preset aliases',()=>{
 const data={top:{HarborTankJeans:1.2},bottom:{LagoonCropSkirt:.9},whole:{'Custom~HarborTankJeans~LagoonCropSkirt':1.4,HarborTankJeans:1.1}};
 for(const [look,top,bottom] of [['Custom~HarborTankJeans~LagoonCropSkirt',1.68,1.26],['Custom~HarborTankJeans~CitrusTankShorts',1.2,1],['HarborTankJeans',1.32,1.1],['Custom~HarborTankJeans~HarborTankJeans',1.32,1.1]]){const fit=fitScales(data,look,outfitIdentities(look));assert.ok(Math.abs(fit.top-top)<1e-10);assert.ok(Math.abs(fit.bottom-bottom)<1e-10);}
});
