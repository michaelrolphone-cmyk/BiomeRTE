import {test} from 'node:test';
import assert from 'node:assert/strict';
import * as T from 'three';
import {loadRig} from '../train_movement.mjs';
import {buildBody} from '../web/body.js';
import {bakeVertices,garmentCorners,encode} from '../web/film.js';
import {createNativeFitSizer,outfitIdentities,outfitSlots,fitScales,fitDimensions} from '../web/garments.js';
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
 assert.notDeepEqual(upper.rest,ur);assert.deepEqual(pants.P,pr); // authored contact frame stays outside the body
 assert.equal(resize({wardrobeFitScales:{top:{Pink:1.2},bottom:{Pink:.9}}},'Pink'),false);
 const composed={top:{Pink:1.2},bottom:{Pink:.9},whole:{Pink:1.1,'Custom~Pink~Short':.8}};
 assert.equal(resize({wardrobeFitScales:composed},'Pink'),true);
 assert.ok(Math.abs(upper.edges[2]/ue[2]-1.32)<1e-5);assert.ok(Math.abs(pants.dist[2]/pd[2]-.99)<1e-5);
 const axis=[.65,1.25,.8];const cfg={wardrobeFitScales:{topAxes:{Pink:{width:axis[0],length:axis[1],depth:axis[2]}}}};
 assert.equal(resize(cfg,'Pink'),true);
 const original=upper.constraint.slice();resize({},'Pink');const cc=upper.constraint.slice();resize(cfg,'Pink');
 const dr=(p,i,j)=>[p[j]-p[i],p[j+1]-p[i+1],p[j+2]-p[i+2]];
 for(let i=0;i<cc.length;i+=6){const v=dr(ur,cc[i],cc[i+1]),a=Math.hypot(...v);if(a>1e-5)assert.ok(Math.abs(upper.constraint[i+2]/cc[i+2]-Math.hypot(...v.map((x,j)=>x*axis[j]))/a)<1e-4);}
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
 for(let i=0;i<12;i++)body.update({outfit:'HarborTankJeans',silk:true,action:'wait',wardrobeFitScales:{defaults:{top:{HarborTankJeans:{uniform:1,width:.85,length:1.15,depth:.9}}},whole:{HarborTankJeans:1.1}}},1+i/30);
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

test('anisotropic defaults and look factors multiply independently',()=>{
const data={defaults:{top:{Pink:{uniform:1.2,width:.8,length:1.1,depth:.9}}},topAxes:{Pink:{width:.7}},wholeAxes:{Pink:{length:1.3}},whole:{Pink:.9}};
const f=fitDimensions(data,'Pink',outfitIdentities('Pink'));assert.deepEqual(f.top.map(v=>+v.toFixed(5)),[.756,1.5444,.972]);assert.deepEqual(f.bottom.map(v=>+v.toFixed(5)),[.9,1.17,.9]);
});

test('narrower and longer sweater has actual longer torso coverage while body stays unchanged',{skip:!path},async()=>{
 const {gltf,kit,physics}=await loadRig(path),scene=new T.Scene(),body=buildBody(scene);
 await body.loadPortrait(gltf,physics,kit);let clock=1;const outfit='OatmealSweaterJeans';
 const parts=kit.parts(gltf.scene),item=parts.find(p=>p.k==='Pullover'&&p.labels?.some(([label])=>label==='Pullover body'));
 assert.ok(item);
 function bounds(){
  let first=0,count=0;for(const [label,,n] of item.labels){if(label==='Pullover body'){count=n;break}first+=n}
  const a=item.o.geometry.attributes.position.array,ys=[];
  for(let i=first;i<first+count;i++)ys.push(a[3*i+1]);
  ys.sort((a,b)=>a-b);return {hem:ys[Math.floor(ys.length*.04)],top:ys[Math.floor(ys.length*.96)],area:area(item.o)};
 }
 const step=fit=>body.update({outfit,silk:true,posture:'standing',action:'wait',wardrobeFitScales:fit},clock+=1/30);
 for(let i=0;i<12;i++)step({});const normal=bounds();
 for(let i=0;i<20;i++)step({topAxes:{[outfit]:{width:.6,length:1.35,depth:.7}}});
 const narrow=bounds();console.log('torso coverage metres',normal,narrow);
 assert.ok(narrow.hem<normal.hem-.015,'longer material should cover further downward');
 assert.ok(narrow.top-narrow.hem>normal.top-normal.hem,'actual vertical extent');
});

test('body anchor toggle preserves requested material constraints and geometry remains finite',{skip:!path},async()=>{
 const {gltf,kit,physics}=await loadRig(path),scene=new T.Scene(),body=buildBody(scene);let sim;
 class Observed extends kit.Mechanics{constructor(...args){super(...args);sim=this}}
 await body.loadPortrait(gltf,physics,{...kit,Mechanics:Observed});let t=1;
 const f={top:{Pink:.2},bottom:{Pink:2.5}},step=enabled=>body.update({outfit:'Pink',silk:true,posture:'standing',action:'wait',wardrobeFitScales:{...f,bodyAnchoring:enabled}},t+=1/30);
 for(let i=0;i<15;i++)step(true);
 const constraints=sim.weave.upper.active.constraint.slice(),edges=sim.weave.pants.current.dist.slice(),positions=sim.list.filter(p=>p.cloth&&p.o.visible).map(p=>p.o.geometry.attributes.position.array.slice());
 for(let i=0;i<10;i++)step(false);
 assert.deepEqual(sim.weave.upper.active.constraint,constraints);assert.deepEqual(sim.weave.pants.current.dist,edges);
 const visible=sim.list.filter(p=>p.cloth&&p.o.visible);assert.ok(visible.every(p=>p.o.geometry.attributes.position.array.every(Number.isFinite)));
 assert.ok(visible.some((p,i)=>p.o.geometry.attributes.position.array.some((v,j)=>Math.abs(v-positions[i][j])>1e-4)));
 scene.updateMatrixWorld(true);const item=visible[0],mesh=item.o,g=mesh.geometry,camera=new T.PerspectiveCamera(83,.6,.012,35);camera.updateMatrixWorld(true);
 const raw=Buffer.from(await (await encode(0,camera,1,{parts:[{id:0,mesh,name:'free fabric test',character:true,mat:mesh.material,group:null}],lights:[],video:false},'rear')).arrayBuffer());
 const start=4+raw.readUInt32LE(0),meta=JSON.parse(raw.toString('utf8',4,start)),m=meta.meshes[0];
 const actual=new Float32Array(raw.buffer.slice(raw.byteOffset+start+m.position[0],raw.byteOffset+start+m.position[0]+m.position[1]));
 assert.deepEqual(actual,garmentCorners(g,bakeVertices(mesh).position,3,true));
 for(let i=0;i<5;i++)step(true);assert.deepEqual(sim.weave.upper.active.constraint,constraints);assert.deepEqual(sim.weave.pants.current.dist,edges);
});

test('unrepresentable actual native dimensions fail explicitly and editable values recover',{skip:!path},async()=>{
 const {gltf,kit,physics}=await loadRig(path),scene=new T.Scene(),body=buildBody(scene);
 await body.loadPortrait(gltf,physics,kit);let t=1;
 const step=fit=>body.update({outfit:'Pink',silk:true,posture:'standing',action:'wait',wardrobeFitScales:{top:{Pink:fit}}},t+=1/30);
 for(let i=0;i<4;i++)step(1);
 for(const actual of [1e300,1e-100])assert.throws(()=>step(actual),e=>e.name==='FitGeometryError');
 for(let i=0;i<8;i++)step(.75);
 assert.ok(kit.parts(gltf.scene).filter(p=>p.cloth&&p.o.visible).every(p=>p.o.geometry.attributes.position.array.every(Number.isFinite)));
});
