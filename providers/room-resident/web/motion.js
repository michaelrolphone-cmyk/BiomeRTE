// A track is sampled by elapsed time, including when joining a routine late.
// The server owns the clock. No camera or playback device accumulates steps.
import {Vector3, Quaternion, MathUtils, Matrix4} from 'three';

const upX=new Vector3(1,0,0);
const mix=MathUtils.lerp;
const point=(bone,x=0,y=0,z=0)=>new Vector3(x,y,z).applyMatrix4(bone.matrixWorld);
const weights={L:1,R:-1,both:0};
export function performTrack(track,t,rest,edits){
  if(!track?.length)return;
  const i=track.findIndex(k=>k.at>=t);
  const a=track[Math.max(0,i-1)],b=track[i<0?track.length-1:i];
  const u=i<=0?(i===0?0:1):MathUtils.smootherstep(t,a.at,b.at);
  const w=mix(a.joints?1:0,b.joints?1:0,u);
  if(!w)return;
  // Offsets were fitted from this skeleton's bind pose, not an idle walk
  // cycle. Ease in from the live IK before applying the trained angles.
  for(const [bone,p,q] of rest){
    bone.position.lerp(p,w);
    bone.quaternion.slerp(q,w);
    const key=bone.name;
    if(key==='Pelvis'){
      const pitch=mix(a.pitch||0,b.pitch||0,u);
      bone.quaternion.premultiply(new Quaternion().setFromAxisAngle(upX,pitch*Math.PI/180));
    }else if(key.startsWith('Forearm')){
      // JointPose scales the existing elbow quaternion. Give a straight
      // bind elbow a tiny flexion axis so its bend has a defined direction.
      bone.quaternion.multiply(new Quaternion().setFromAxisAngle(upX,-.001*w));
    }
  }
  for(const [key,angles] of Object.entries(edits)){
    for(let k=0;k<angles.length;k++){
      angles[k]=mix(a.joints?.[key]?.[k]||0,b.joints?.[key]?.[k]||0,u);
    }
  }
  let flight;
  if(a.jump||b.jump){
    const arc=(t-a.at)/(b.at-a.at),v=b.jump ? .5*arc : .5+.5*arc;
    flight=.911+4.905*(a.jump||b.jump)**2*v*(1-v);
  }
  const four=a.support==='four'&&b.support==='four'&&a.pitch!==b.pitch;
  const bridge=four ? {weight:Math.min(1,12*u*(1-u)),span:mix(a.pitch>100?1.09:1.17,b.pitch>100?1.09:1.17,u)} : null;
  return {weight:w,flight,bridge,leg:mix(weights[a.support]||0,weights[b.support]||0,u),
    hands:mix(a.hands||0,b.hands||0,u)};
}

const hulls=new WeakMap();
function solePoints(sim){
  let hull=hulls.get(sim);
  if(hull)return hull;
  // Derive the contact envelope from the installed mesh. Cache the extreme
  // points in bone space; no mesh data needs to travel in a track.
  hull=[];
  const axes=[];
  for(let x=-1;x<=1;x++)for(let y=-2;y<=2;y++)for(let z=-2;z<=2;z++){
    if(x||y||z)axes.push(new Vector3(x,y,z));
  }
  for(const {o,k,labels} of sim.list){
    if(k!=='Surface'||!o.skeleton||!labels?.some(([name])=>/^(Foot contour|Palm|Face)/.test(name)))continue;
    const attr=o.geometry.attributes,slot=attr.skinIndex.getX(0);
    const bone=o.skeleton.bones[slot];
    if(!/^(Foot|Hand|Head)/.test(bone.name))continue;
    const local=o.skeleton.boneInverses[slot].clone().multiply(o.bindMatrix);
    const p=new Vector3(),best=axes.map(()=>-Infinity),vertices=axes.map(()=>new Vector3());
    for(let n=0;n<attr.position.count;n++){
      p.fromBufferAttribute(attr.position,n).applyMatrix4(local);
      for(let k=0;k<axes.length;k++){
        const d=p.dot(axes[k]);
        if(d>best[k]){best[k]=d;vertices[k].copy(p)}
      }
    }
    hull.push([bone,vertices]);
  }
  hulls.set(sim,hull);
  return hull;
}

export function supportHeights(sim){
  const j=sim.joints;
  const h={Head:point(j.Head).y-.11,Pelvis:point(j.Pelvis).y-.095};
  for(const side of ['L','R']){
    h['Knee'+side]=point(j['Shin'+side]).y-.046;
    h['Elbow'+side]=point(j['Forearm'+side]).y-.04;
    h['Foot'+side]=point(j['Foot'+side],0,-.067).y;
    h['Hand'+side]=point(j['Hand'+side]).y-.014;
  }
  for(const [bone,vertices] of solePoints(sim)){
    const e=bone.matrixWorld.elements;
    let y=Infinity;
    for(const v of vertices)y=Math.min(y,e[1]*v.x+e[5]*v.y+e[9]*v.z+e[13]);
    h[bone.name]=y;
  }
  return h;
}

export function massCenter(j){
  const pos=k=>point(j[k]);
  // Approximate segment mass fractions, evaluated between joint centers.
  const m=new Vector3();
  for(const [key,w] of Object.entries({Pelvis:.24,Spine:.10,Chest:.20,Head:.08})){
    m.addScaledVector(pos(key),w);
  }
  for(const side of 'LR')for(const [key,w] of Object.entries({
    UpperArm:.016,Forearm:.022,Hand:.012,Thigh:.05,Shin:.066,Foot:.024
  }))m.addScaledVector(pos(key+side),w);
  return m;
}

// Hold both palms against the mat during a downward-dog / plank transfer.
// Reorient the shoulders without extending the limbs, then distribute the
// remaining height error across the palm-to-toe span by pitching the body.
function transfer(sim,{span,weight}){
  const j=sim.joints,world=b=>b.getWorldQuaternion(new Quaternion());
  for(let n=0;n<3;n++){
    const y=supportHeights(sim).FootL;
    for(const side of 'LR'){
      const sign=side==='L'?1:-1;
      const arm=j['UpperArm'+side],hand=j['Hand'+side];
      const origin=point(arm),target=point(j['Foot'+side]);
      target.x=sign*.17;
      target.y=y+.036;
      target.z+=span;
      const aim=new Quaternion().setFromUnitVectors(
        point(hand).sub(origin).normalize(),target.sub(origin).normalize());
      arm.quaternion.slerp(world(arm.parent).invert().multiply(aim).multiply(world(arm)),weight);
      const palm=new Quaternion().setFromRotationMatrix(new Matrix4().makeBasis(
        new Vector3(0,sign,0),new Vector3(0,0,-1),new Vector3(-sign,0,0)));
      hand.quaternion.slerp(world(hand.parent).invert().multiply(palm),weight);
    }
    sim.root.updateMatrixWorld(true);
    const h=supportHeights(sim),distance=point(j.HandL).z-point(j.FootL).z;
    j.Pelvis.rotateX((h.HandL-h.FootL)/Math.max(.5,distance)*Math.min(1,weight*2.7));
    sim.root.updateMatrixWorld(true);
  }
}

export function plantTrack(training,sim){
  if(training.bridge)transfer(sim,training.bridge);
  const j=sim.joints,{leg,hands,weight}=training;
  const height=Math.min(...Object.values(supportHeights(sim)));
  const anchor=point(j.FootR).lerp(point(j.FootL),.5+.5*leg);
  // Single-foot balances pivot about the same footprint as the entry stance.
  anchor.x-=.072*leg;
  const palms=point(j.HandL).lerp(point(j.HandR),.5);
  palms.z-=.58;
  anchor.lerp(palms,hands);
  const hips=j.Pelvis.position;
  hips.x-=weight*anchor.x;
  hips.z-=weight*anchor.z;
  hips.y-=height<0 ? height : weight*height;
  if(training.flight){
    // The mass center follows a ballistic path even as knees tuck upward.
    const center=massCenter(j);
    hips.y+=Math.max(0,training.flight-center.y+height);
    hips.z+=weight*anchor.z-center.z;
  }
  sim.root.updateMatrixWorld(true);
  sim.skel.update();
}
