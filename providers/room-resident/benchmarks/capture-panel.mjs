// Neutral, two-panel sewn cotton sample for the isolated owner benchmark.
// Only the test HTTP server substitutes this for the enrolled cast assets.
import * as T from 'three';
import {assemblePattern} from '../web/sewn-pattern.js';
import {reduceDraft,denseBinding,updateAcceptedDense,installConstitutiveHistory} from '../web/adaptive_garment.js';
import {constraints} from '../web/textile_physics.js';
import {PRESETS} from '../web/textile_presets.js';
import {capturePhysical} from '../web/host_checkpoint.js';

function panel(id,x){
  const p=[],faces=[],uv=[];
  for(let j=0;j<9;j++)for(let i=0;i<9;i++){
    p.push([x+i*.01,1+j*.01,0]);uv.push([i*.01,j*.01]);
    if(i&&j){const k=9*j+i;faces.push([k-10,k-9,k],[k-10,k,k-1]);}
  }
  return {id,p,faces,uv,material:'cotton'};
}
export function buildBody(scene){
  const draft={panels:[panel('A',0),panel('B',.08)],seams:[{name:'weld',
    a:['A',Array.from({length:9},(_,i)=>i*9+8)],b:['B',Array.from({length:9},(_,i)=>i*9)]}]};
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
  const root=new T.Group(),eyes=new T.Group(),phone=new T.Group();
  scene.add(root);root.add(eyes,phone);
  const cloth=new T.BufferGeometry();
  cloth.setIndex(dense.faces.flat());
  const surface=new T.Mesh(cloth,new T.MeshStandardMaterial({color:0x477684,side:T.DoubleSide}));
  surface.name='Cotton';root.add(surface);
  function drawCapture(){
    cloth.setFromPoints(dense.p);cloth.computeVertexNormals();cloth.computeBoundingSphere();
  }
  drawCapture();
  const item={id:'skin',o:{visible:true,geometry:{index:{array:[0,1,2]}}}};
  const B=new Float64Array(36);
  for(const [i,p] of [[0,0,-1],[0,2,-1],[1,0,-1]].entries())B.set(p.map(c=>c/.0024),12*i);
  const p=new Float64Array([0,4,0,4,2,0,8,.1,0]);
  const guide={id:7,m:3,p,prev:p.slice(),radius:[.12,.12,.12],len:[0,Math.hypot(4,2),Math.hypot(4,1.9)]};
  const geometry=new T.BufferGeometry().setAttribute('position',new T.BufferAttribute(new Float32Array(9),3));
  const sim={wardrobeTextiles:{articles:[a],report:{checked:true},drawCapture},
    fabric:{base:[[item,3]],B},contact15:{hands:{},holds:{}},
    hair:{groups:[{on:true,it:{k:'HairBraid',o:{visible:true,geometry}},
      groom:{guides:[guide],render:()=>guide.p.slice()}}],contact:{project(){}}}};
  return {root,eyes,phone,captureSimulation:()=>({sim,matrix:root.matrixWorld,locks:{}}),
    posePoints:()=>({Nose:[.08,1.04,.033]}),refreshPresentation(){},async updateAsync(){},
    checkpoint:({mesh})=>({pose:[root.position.x],native:{garments:{textiles:{entries:[{mesh:mesh(m)},{mesh:mesh(dense)}]}}}}),
    restoreCheckpoint({pose,native},state,{installMesh}){
      const [low,high]=native.garments.textiles.entries;
      installMesh(m,low.mesh);installMesh(dense,high.mesh);root.position.x=pose[0];
      root.updateMatrixWorld(true);drawCapture();
    }};
}
export function buildBedroom(scene){
  const root=new T.Group(),light=new T.PointLight(0xffffff,.3);
  light.position.set(.04,1.13,.29);root.add(light);scene.add(root);
  const idle={checkpoint:()=>({}),restoreCheckpoint(){}};
  return {root,quiltPhysics:idle,textiles:idle,prepareCapture(){},contactShapes:()=>[]};
}
if(typeof process!=='undefined'&&process.argv[1]?.endsWith('capture-panel.mjs')){
  const scene=new T.Scene(),body=buildBody(scene),room=buildBedroom(scene);
  const state={clock:13.8,roomRevision:'cotton',portraitDigest:null};
  const physical=await capturePhysical({room,body,state,captureOnly:true,wall:2});
  const camera={lens:'phone',matrix:new T.Matrix4().makeTranslation(.08,1.04,.4).toArray(),
    focus:.367,fov:48,near:.012,far:35};
  process.stdout.write(JSON.stringify({version:1,requestId:'f'.repeat(32),frame:0,capturedAt:110,
    camera,state,physical,cameraBases:{room:{},follow:{},eyes:{},phone:{},eyePosition:[0,1,0]}}));
}
