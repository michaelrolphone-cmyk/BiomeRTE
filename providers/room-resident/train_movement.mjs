// Offline deterministic coordinate descent in the installed skeleton.
// PORTRAIT_PACK=/path/to/portrait.gz node train_movement.mjs > movement.json
// Only the resulting bounded offsets belong in the repository.
import * as T from 'three';
import {GLTFLoader} from 'three/addons/loaders/GLTFLoader.js';
import {readFileSync} from 'node:fs';
import {fileURLToPath} from 'node:url';
import {gunzipSync} from 'node:zlib';
import {performTrack, supportHeights, massCenter} from './web/motion.js';

export async function loadRig(source){
  // The runtime passes the same bytes it checked against the enrolled digest.
  const pack=gunzipSync(Buffer.isBuffer(source)?source:readFileSync(source));
  const m=12+pack.readUInt32LE(0),p=m+pack.readUInt32LE(4);
  const src=pack.toString('utf8',p).replaceAll('"three"',JSON.stringify(import.meta.resolve('three')));
  const kit=await import('data:text/javascript;base64,'+Buffer.from(src).toString('base64'));
  const bytes=(a,b)=>pack.buffer.slice(pack.byteOffset+a,pack.byteOffset+b);
  globalThis.ProgressEvent??=class extends Event {};
  globalThis.self??=globalThis;
  globalThis.createImageBitmap??=async()=>({width:1,height:1});
  const gltf=await new GLTFLoader().parseAsync(bytes(12,m),'');
  return {gltf,kit,physics:bytes(m,p)};
}

export async function calibrationRig(path){
  const {gltf:{scene},kit,physics}=await loadRig(path);
  const sim=new kit.Mechanics(scene,kit.parts(scene),physics);
  const editor=new kit.Editor(sim,new kit.JointPose(sim));
  const rest=Object.values(sim.joints).map(b=>[b,b.position.clone(),b.quaternion.clone()]);
  const bounds=Object.fromEntries(kit.segments.map(({key,axes})=>[key,axes]));
  function solve(frame,t=0){
    for(const [bone,p,q] of rest){bone.position.copy(p);bone.quaternion.copy(q)}
    const training=performTrack(Array.isArray(frame)?frame:[{...frame,at:0}],t,rest,editor.values);
    editor.apply();
    sim.contact=false;
    sim.pose(1/30,true,false);
    return training;
  }
  return {sim,bounds,solve};
}

const arms=(lift,forward=0,twist=0,bend=0)=>({
  UpperArmL:[lift,forward,twist],UpperArmR:[lift,forward,twist],ForearmL:[bend,0],ForearmR:[bend,0]});
const legs=(hip,side,knee,ankle=hip-knee)=>({
  ThighL:[hip,side,0],ThighR:[hip,side,0],ShinL:[knee],ShinR:[knee],
  FootL:[ankle,-side,0],FootR:[ankle,-side,0]});
const align={Spine:[0,0,0],Chest:[0,0,0]};
const seeds={
  mountain:{...arms(9),...align,...legs(0,0,0)},
  chair:{...arms(152,12),Spine:[20,0,0],Chest:[10,0,0],Neck:[-15,0,0],...legs(54,0,80)},
  tree:{...arms(155,0,45,32),...align,...legs(0,0,0),
    ThighR:[44,30,48],ShinR:[92],FootR:[18,0,35]},
  warrior_ii:{...arms(90),...align,Head:[0,61,0],Neck:[0,21,0],
    ThighL:[31,26,19],ShinL:[62],FootL:[-28,-6,26],
    ThighR:[0,34,0],ShinR:[0],FootR:[0,-26,0]},
  goddess:{...arms(91,0,80,88),...align,...legs(31,25,68,-27),
    ThighL:[31,34,-42],ThighR:[31,34,-42]},
  triangle:{...arms(90),...legs(0,26,0),Spine:[0,0,-30],Chest:[0,0,-30],
    Neck:[0,-25,0],Head:[0,-47,0]},
  high_lunge:{...arms(155,4),...align,ThighL:[65,2,0],ShinL:[78],FootL:[-13,0,0],
    ThighR:[-43,3,0],ShinR:[0],FootR:[18,0,0]},
  star:{...arms(135),...legs(0,25,0),...align},
  salute:{...arms(155),...legs(0,0,0),...align,Head:[-10,0,0]},
  scale:{...arms(90),...legs(0,0,0),Spine:[37,0,0],Chest:[34,0,0],
    Neck:[-22,0,0],Head:[-18,0,0],ThighR:[-69,6,0],FootR:[49,0,0]},
  arabesque:{...arms(90),UpperArmL:[11,104,0],...legs(0,0,0),
    Spine:[17,0,0],Chest:[8,0,0],Head:[-16,0,0],ThighR:[-54,6,0],FootR:[52,0,0]},
  passe:{...arms(130,3,28,36),...align,...legs(0,0,0),
    ThighR:[52,22,42],ShinR:[92],FootR:[53,0,0]},
  tuck:{...arms(16,79,0,12),Spine:[15,0,0],Chest:[11,0,0],...legs(97,5,92,45)},
  straddle:{...arms(72,36),...align,...legs(37,60,3,51),FootL:[51,-5,0],FootR:[51,-5,0]},
  downward_dog:{...arms(155,0,68,44),...legs(100,0,0,-37),
    HandL:[-42,26,-45],HandR:[-42,26,-45],ForearmL:[44,-70],ForearmR:[44,-70]},
  plank:{...arms(9,75,12,4),...legs(0,0,0,-7),
    HandL:[-74,32,-60],HandR:[-74,32,-60]},
  handstand:{...arms(155,4,80,46),...align,...legs(0,0,0,51),
    HandL:[-68,15,0],HandR:[-68,15,0],ForearmL:[46,-65],ForearmR:[46,-65]}
};
const sq=x=>x*x;
const point=(j,key,x=0,y=0,z=0)=>new T.Vector3(x,y,z).applyMatrix4(j[key].matrixWorld);
function train(name,seed,{sim,solve,bounds}){
  const joints=structuredClone(seed),frame={joints};
  const single=['tree','passe','arabesque','scale'].includes(name),inv=name==='handstand';
  const floor=name==='plank'||name==='downward_dog';
  if(floor){frame.pitch=name==='plank'?74:140;frame.support='four'}
  if(single)frame.support='L';
  if(inv){frame.pitch=180;frame.support='hands'}
  const j=sim.joints,p=(key,...v)=>point(j,key,...v);
  const keys=Object.keys(joints).flatMap(k=>joints[k].map((_,i)=>[k,i]));
  const coupled=floor||['mountain','chair','goddess','star','salute','handstand'].includes(name);
  if(floor)keys.push(['pitch',0]);
  function loss(){
    if(coupled)for(const k of Object.keys(joints))if(k.endsWith('L'))joints[k.slice(0,-1)+'R']=joints[k].slice();
    solve(frame);
    const m=massCenter(j),h=supportHeights(sim);
    const L=p('FootL'),R=p('FootR'),lh=p('HandL'),rh=p('HandR');
    const mid=L.clone().lerp(R,.5);
    let penalty=0;
    for(const [key,i] of keys)if(key!=='pitch'){
      penalty+=(inv||floor ? .00008 : .006)*sq(joints[key][i]-seed[key][i]);
    }
    if(floor){
      const dir=q=>q.transformDirection(j.HandL.matrixWorld);
      const palm=dir(new T.Vector3(-1,0,0)),fingers=dir(new T.Vector3(0,-1,0));
      return penalty+800*sq(palm.y+1)+1300*sq(fingers.y)+350*sq(fingers.z-1)
        +2000*sq(lh.x-.165)+1400*sq((lh.z-L.z)-1.13)
        +25000*sq(h.FootL-h.HandL)+1000*sq(Math.max(0,h.HandL-h.Head+.15));
    }
    if(inv){
      for(const side of 'LR'){
        const key='Hand'+side,dir=q=>q.transformDirection(j[key].matrixWorld);
        const palm=dir(new T.Vector3(side==='L'?-1:1,0,0));
        const fingers=dir(new T.Vector3(0,-1,0));
        penalty+=700*sq(palm.y+1)+1800*sq(fingers.y)+300*sq(fingers.z+1)
          +9500*sq(Math.abs(p(key).x)-.16)+1100*sq(p(key).z-m.z);
      }
      return penalty+5000*sq(h.HandL-h.HandR)+2500*sq(lh.x+rh.x)
        +6000*sq(Math.max(0,h.HandL-h.Head+.074))+5000*sq(m.x);
    }
    if(['tuck','straddle'].includes(name)){
      const footClear=Math.min(h.FootL,h.FootR)-h.Pelvis;
      return penalty+700*sq(lh.y-rh.y)+500*sq(Math.min(0,footClear+(name==='tuck' ? .27 : .47)))
        +150*sq(Math.max(0,.065-Math.abs(lh.x-p('ShinL').x)));
    }
    penalty+=single?4800*sq(m.x-L.x)+2800*sq(m.z-L.z)
      :80000*sq(h.FootL-h.FootR)+850*sq(Math.max(0,Math.abs(m.z-mid.z)-.02))+1000*sq(Math.max(0,Math.abs(m.x-mid.x)-Math.abs(L.x-R.x)*.26));
    for(const side of single?'L':'LR'){
      if(side==='R'&&name==='high_lunge')continue;
      const up=new T.Vector3(0,1,0).transformDirection(j['Foot'+side].matrixWorld);
      penalty+=350*(sq(up.x)+sq(up.z));
    }
    if(name==='tree'||name==='passe'){
      const ankle=p('ShinL',-.105,name==='tree'?-.09:.02,0);
      penalty+=1800*R.distanceToSquared(ankle)+700*sq(Math.max(0,p('ShinR').x+.235))
        +900*sq(Math.max(0,.09-(lh.x-rh.x)));
    }
    if(name==='scale')penalty+=350*sq(R.y-p('Pelvis').y)+250*sq(p('Neck').y-p('Pelvis').y);
    if(name==='high_lunge')penalty+=1200*sq(Math.max(0,.8-L.z+R.z));
    if(name==='warrior_ii')penalty+=1200*sq(Math.max(0,.82-L.x+R.x))+430*sq(L.z-R.z);
    return penalty;
  }
  const start=loss();
  let best=start;
  for(const step of [12,8,5,3,2,1,.5,.25]){
    for(let rep=0;rep<(floor?8:4);rep++){
      const prev=best;
      for(const [k,i] of keys){
        if(coupled&&k.endsWith('R'))continue;
        if(k==='pitch'){
          const pitch=frame.pitch;
          let chosen=pitch;
          for(const delta of [-step,step]){
            frame.pitch=pitch+delta;
            const score=loss();
            if(score<best){best=score;chosen=frame.pitch}
          }
          frame.pitch=chosen;
          continue;
        }
        if((inv||floor)&&!/^(UpperArm|Forearm|Hand)/.test(k))continue;
        if(single&&k==='FootL')continue;
        const coupledFoot=single&&k==='ThighL'&&i<2;
        const v=joints[k][i],[,hi,lo]=bounds[k][i];
        let chosen=v;
        for(const delta of [-step,step]){
          const val=v+delta;
          if(k.startsWith('Foot')&&i===1&&Math.abs(val)>26)continue;
          if(val<lo||val>hi||Math.abs(val-seed[k][i])>(inv||floor?155:14))continue;
          joints[k][i]=val;
          if(coupledFoot)joints.FootL[i]=i?-val:val;
          const score=loss();
          if(score<best){best=score;chosen=val}
        }
        joints[k][i]=chosen;
        if(coupledFoot)joints.FootL[i]=i?-chosen:chosen;
      }
      if(prev===best)break;
    }
  }
  loss();
  console.error(name,start.toFixed(4),'->',best.toFixed(4));
  for(const [k,v] of Object.entries(joints))if(v.every(a=>a===0))delete joints[k];
  return frame;
}

if(process.argv[1]===fileURLToPath(import.meta.url)){
  const rig=await calibrationRig(process.env.PORTRAIT_PACK);
  const result=Object.fromEntries(Object.entries(seeds).map(([name,seed])=>[name,train(name,seed,rig)]));
  console.log('{\n'+Object.entries(result).map(([k,v])=>'  '+JSON.stringify(k)+': '+JSON.stringify(v)).join(',\n')+'\n}');
}
