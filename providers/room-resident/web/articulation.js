// Native continuous articulation is layered over the existing solved IK.
// No authored rest-pose is substituted for a measured body. The original
// tissue/garment/finger solver receives these changes before integration.
import * as T from 'three';
import catalog from './objects.json' with {type:'json'};
const V=()=>new T.Vector3(), Q=()=>new T.Quaternion();
const core=/^(Pelvis|Spine|Chest)$/, leg=/^(Thigh|Shin|Foot)[LR]$/, digits=/^(Thumb|Index|Middle|Ring|Little)[LR]$/, arm=/^(UpperArm|Forearm|Hand|Thumb|Index|Middle|Ring|Little)[LR]$/;
const smooth=(a,b,x)=>T.MathUtils.smoothstep(x,a,b);
// A common continuous wrist weight field for the forearm surface, hand
// surface and the native tissue lattice. Repartition their existing pair
// weight rather than inventing other joint influences or changing topology.
export function wristInfluence(distance){return T.MathUtils.smootherstep(distance,-.024,.0135);}
function pairWeight(indices,weights,io,wo,fore,hand,fraction){
  let total=0,oldHand=0;const slots=[];
  for(let k=0;k<4;k++){
    const bone=indices[io+k],w=weights[wo+k];
    if(bone===fore||bone===hand){
      total+=w;if(bone===hand)oldHand+=w;slots.push(k);
    }else if(w===0)slots.push(k);
  }
  if(total<1e-7||slots.length<2||Math.abs(oldHand-total*fraction)<1e-7)return false;
  for(const k of slots){indices[io+k]=fore;weights[wo+k]=0;}
  indices[io+slots[0]]=fore;weights[wo+slots[0]]=total*(1-fraction);
  indices[io+slots[1]]=hand;weights[wo+slots[1]]=total*fraction;
  return true;
}
// Preserve the wrist centre, bind matrices, triangle IDs, anatomical
// physics lattice and surface maps. A uniform hand bone scale lengthens
// the hand and its articulated surface without moving the wrist joint.
// Both the visual mesh and tissue sites receive the same smooth weighting.
export function fitResidentHands(sim,factor=1.14){
  if(!(Number.isFinite(factor)&&factor>0))throw RangeError('Invalid hand fit');
  const model=sim.root,inv=new T.Matrix4(),toModel=new T.Matrix4(),point=V(),wrist=V(),axis=V(),stats=[];
  model.updateMatrixWorld(true);inv.copy(model.matrixWorld).invert();
  for(const side of ['L','R']){
    const hand=sim.joints['Hand'+side],fore=sim.joints['Forearm'+side];
    if(!hand?.isBone||!fore?.isBone)continue;
    wrist.setFromMatrixPosition(hand.matrixWorld).applyMatrix4(inv);
    axis.copy(wrist).sub(point.setFromMatrixPosition(fore.matrixWorld).applyMatrix4(inv)).normalize();
    let vertices=0,sites=0,paired=0;
    for(const item of sim.list){
      const mesh=item.o,g=mesh.geometry,a=g?.attributes,skel=mesh.skeleton;
      if(!skel||!a.position||!a.skinIndex||!a.skinWeight||a.skinIndex.itemSize!==4||a.skinWeight.itemSize!==4||
        !a.skinIndex.array||!a.skinWeight.array)continue;
      const hi=skel.bones.indexOf(hand),fi=skel.bones.indexOf(fore);if(hi<0||fi<0)continue;
      toModel.multiplyMatrices(inv,mesh.matrixWorld);
      // The enrolled GLB may share accessor backing across skin primitives.
      // Copy each real attribute into independent packed native arrays before
      // changing indices; never let one side rewrite another primitive.
      const ids=new Uint16Array(a.position.count*4),weights=new Float32Array(a.position.count*4);
      for(let i=0;i<a.position.count;i++)for(let j=0;j<4;j++){
        ids[4*i+j]=a.skinIndex.getComponent(i,j);weights[4*i+j]=a.skinWeight.getComponent(i,j);
      }
      let changed=false;
      for(let i=0;i<a.position.count;i++){
        const k=4*i;
        if(![0,1,2,3].some(j=>(ids[k+j]===fi||ids[k+j]===hi)&&weights[k+j]>1e-7))continue;
        const d=point.fromBufferAttribute(a.position,i).applyMatrix4(toModel).sub(wrist).dot(axis);
        if(d<-.025||d>.045)continue;
        paired++;
        if(pairWeight(ids,weights,k,k,fi,hi,wristInfluence(d))){vertices++;changed=true;}
      }
      if(changed){g.setAttribute('skinIndex',new T.BufferAttribute(ids,4));g.setAttribute('skinWeight',new T.BufferAttribute(weights,4));}
    }
    const si=sim.skel.bones.indexOf(hand),sf=sim.skel.bones.indexOf(fore),S=sim.sites;
    if(si>=0&&sf>=0&&S?.length%21===0){
      for(let k=0;k<S.length;k+=21){
        if(![0,1,2,3].some(j=>(S[k+13+j]===sf||S[k+13+j]===si)&&S[k+17+j]>1e-7))continue;
        const d=point.fromArray(S,k).multiplyScalar(.0024).sub(wrist).dot(axis);
        if(d<-.025||d>.045)continue;
        if(pairWeight(S,S,k+13,k+17,sf,si,wristInfluence(d)))sites++;
      }
    }
    hand.scale.multiplyScalar(factor);stats.push({side,vertices,sites,paired,factor});
  }
  model.updateMatrixWorld(true);sim.skel.update();
  sim.handFitFactor=factor;
  return stats;
}
export const copyControls=values=>Object.fromEntries(Object.entries(values).map(([k,v])=>[k,[...v]]));
const same=(a,b)=>a.every((v,i)=>Math.abs(v-b[i])<1e-5);
const zero=a=>a.map(()=>0);
export function controls(state,segments,body,hold,tap,policy,training,bones=[]) {
  const requested=copyControls(state.jointOffsets||{}), applied=copyControls(requested), constraints={};
  const action=state.action,t=state.progress||0;
  const liveNative=!!state.actionId&&!state.directArticulation;
  const motorWeight=liveNative&&(policy||training||state.motionTrack||action==='dance'||action==='pose')?1:0;
  const transport=liveNative&&['walk','sit','stand','lie','sleep'].includes(action)?smooth(0,.12,t)*(1-smooth(.88,1,t)):0;
  const contacts=new Map();
  for(const l of body.limbs){
    if(l.contact&&l.contact.weight>0)contacts.set(l.s===1?'L':'R',l.contact.weight);
  }
  if(tap){contacts.set('R',tap);contacts.set('L',Math.max(hold,contacts.get('L')||0));}
  // A handset is a supported, mobile rigid tool. In free articulation the
  // hand can move it without dropping it. Retain the actual support digits.
  const mobilePhone=!!hold&&state.phoneHeld&&!state.grip&&!tap&&(!liveNative||action==='look'||action==='express');
  // A held quilt is a deformable object; the cloth solver uses final pads
  // rather than imposing a fixed world position. Its grasp digits remain
  // bound, while a free arm/body edit can move the actual held material.
  const mobileCloth=state.grip?.id==='quilt'&&(!liveNative||state.directArticulation);
  const bodyWeights={},bodyConstraints={};
  for(const key of new Set([...Object.keys(applied),...bones])){
    const values=applied[key];let weight=0,reason='native motion support';
    if(motorWeight)weight=1;
    else if(core.test(key)||leg.test(key))weight=transport;
    const side=key.at(-1);
    const grip=contacts.get(side)||0;
    if((core.test(key)&&contacts.size&&!mobileCloth)||(arm.test(key)&&grip&&!mobileCloth)){
      weight=Math.max(weight,core.test(key)?Math.max(0,...contacts.values()):grip);reason='native hand contact';
    }
    if(mobileCloth&&digits.test(key)&&grip){weight=Math.max(weight,grip);reason='native hand contact';}
    if(hold&&digits.test(key)&&side==='L'){weight=Math.max(weight,hold);reason='native hand contact';}
    if(hold&&!mobilePhone&&!mobileCloth&&(core.test(key)||arm.test(key)&&side==='L')){
      weight=Math.max(weight,hold);reason='native hand contact';
    }
    if(bones.includes(key)){
      // Native contact or an explicit locomotion/performance operation owns
      // its physical chain. An absolute learned base is not a hidden override.
      const nativeWeight=liveNative&&!['wait','express'].includes(action)?smooth(0,.12,t)*(1-smooth(.88,1,t)):0;
      if(nativeWeight>weight){weight=nativeWeight;reason='native motion support';}
      bodyWeights[key]=1-weight;if(weight)bodyConstraints[key]=reason;
    }
    if(weight&&values){
      applied[key]=values.map(v=>v*(1-weight));
      if(!same(values,applied[key]))constraints[key]=reason;
    }
  }
  return {requested,applied,constraints,mobilePhone,mobileCloth,bodyWeights,bodyConstraints,poseSpan:{}};

}
// Native JointPose applies the offsets to the existing local flexion and
// clamps actual anatomical elbow and knee angles, not just the UI range.
export function jointLimits(plan,base,segments){
  for(const [key,values] of Object.entries(plan.applied)){
    const flex=key.startsWith('Forearm')?[4,135]:key.startsWith('Shin')?[0,92]:null;
    if(!flex||!values[0]||!base[key])continue;
    const current=base[key].angleTo(Q())*180/Math.PI;
    const axis=segments.find(s=>s.key===key).axes[0],v=T.MathUtils.clamp(values[0],Math.max(axis[2],flex[0]-current),Math.min(axis[1],flex[1]-current));
    if(Math.abs(v-values[0])>1e-5){values[0]=v;plan.constraints[key]='native joint limit';}
  }
}
export function applyControls(editor,native,plan,segments,fraction=1) {
  for(const {key,axes} of segments){
    const baseline=native[key],delta=plan.applied[key];
    for(let i=0;i<axes.length;i++){
      const [,hi,lo]=axes[i];
      const weight=typeof fraction==='number'?fraction:(fraction[key]??1);
      editor.values[key][i]=T.MathUtils.clamp(baseline[i]+(delta?.[i]||0)*weight,lo,hi);
    }
  }
}
export function limited(plan,native,editor,fraction) {
  // The direct component is distinct from incidental native motion.
  for(const [key,requested] of Object.entries(plan.requested)){
    const applied=plan.applied[key].map((v,i)=>editor.values[key][i]-native[key][i]);
    if(!same(applied,plan.applied[key])&&!plan.constraints[key])plan.constraints[key]=(typeof fraction==='number'?fraction:(fraction[key]??1))<1?'support collision':'native joint limit';
    plan.applied[key]=applied.map((v,i)=>Math.abs(v)<1e-8?0:v);
    // An unchanged request with a temporary native grip is a no-op, not failure.
    if(same(requested,plan.applied[key]))delete plan.constraints[key];
  }
  return plan;
}
// Reuse the native bedding contact capsule dimensions; floor/soft supports
// are physically located from their actual authored object pose. These are
// capsule contact measurements, not a claim of full-body mesh dynamics.
const links=[['Pelvis','Spine',.155],['Spine','Neck',.14],['Neck','Head',.102],
  ['UpperArmL','UpperArmR',.10],['ThighL','ThighR',.13],
  ...['L','R'].flatMap(s=>[['Thigh'+s,'Shin'+s,.084],['Shin'+s,'Foot'+s,.056],
    ['UpperArm'+s,'Forearm'+s,.056],['Forearm'+s,'Hand'+s,.044]])];
function solidSupports(state){
  const result=[];
  for(const [id,def] of Object.entries(catalog)){
    if(!/^(bed|mattress|pillow(?:_\d+)?|bench|cushion)$/.test(id))continue;
    const pos=state.objects?.[id]||def.center;
    let center=pos.slice(0,3),size=def.size;
    if(id==='bed'){
      const top=pos[1]+def.surface;
      center=[pos[0],top/2,pos[2]];size=[size[0],top,size[2]];
    }
    result.push({id,center,size,yaw:pos[3]||0});
  }
  return result;
}
function signedBox(p,solid) {
  const {center:c,size:s,yaw}=solid,cs=Math.cos(yaw),sn=Math.sin(yaw);
  const x=p.x-c[0],z=p.z-c[2],q=[Math.abs(x*cs-z*sn)-s[0]/2,Math.abs(p.y-c[1])-s[1]/2,Math.abs(x*sn+z*cs)-s[2]/2];
  return Math.hypot(...q.map(v=>Math.max(0,v)))+Math.min(0,Math.max(...q));
}
function segmentBox(a,b,solid){
  // Signed distance to the oriented support is convex along a capsule's
  // segment. Solve to half-millimetre metric precision, not a spatial grid.
  let lo=0,hi=1;const span=a.distanceTo(b),p=V(),at=t=>signedBox(p.copy(a).lerp(b,t),solid);
  while((hi-lo)*span>.0005){
    const l=(2*lo+hi)/3,r=(lo+2*hi)/3;
    if(at(l)<at(r))hi=r;else lo=l;
  }
  return Math.min(at(lo),at(hi),at((lo+hi)/2));
}
export function supportGeometry(joints,worldMatrix,state){
  const points=Object.fromEntries(Object.entries(joints).filter(([,j])=>j?.isObject3D)
    .map(([k,j])=>[k,j.getWorldPosition(V()).applyMatrix4(worldMatrix)]));
  const solids=solidSupports(state),measurements={};
  for(const [a,b,r] of [...links,['Head','Head',.11],['HandL','HandL',.035],['HandR','HandR',.035]]){
    if(!points[a]||!points[b])continue;
    const A=points[a],B=points[b],key=a+'-'+b;
    measurements[key+'|floor']=Math.min(A.y,B.y)-r;
    for(const solid of solids){
      // Only solids within the capsule's possible broad phase need the
      // closest-segment measurement; include positive measured clearances.
      measurements[key+'|'+solid.id]=segmentBox(A,B,solid)-r;
    }
  }
  const floor=Math.min(...Object.entries(measurements).filter(([k])=>k.endsWith('|floor')).map(([,v])=>v));
  const support=Math.min(...Object.entries(measurements).filter(([k])=>!k.endsWith('|floor')).map(([,v])=>v));
  return {floorClearance:floor,supportClearance:support,measurements};
}
export function violatedSupports(candidate,baseline) {
  // The legacy native seated/lying support already compresses a bed.
  // Measure and prevent NEW penetration, not preserve fictitious clearance.
  return Object.entries(candidate.measurements).filter(([key,depth])=>depth<-.002&&depth<(baseline.measurements[key]??Infinity)-.002).map(([key])=>key);
}
export const collisionWorse=(candidate,baseline)=>violatedSupports(candidate,baseline).length>0;

function influencing(keys,violations,joints){
  const affected=new Set();
  for(const path of violations){
    for(const name of path.split('|')[0].split('-')){
      let node=joints[name];while(node){affected.add(node);node=node.parent;}
    }
  }
  return keys.filter(k=>affected.has(joints[k]));
}

// Preserve unobstructed independent joints. Resolve actual coupled contact
// constraints at their influencing native skeleton branches, not by
// uniformly throwing away all arm/head/finger changes when one foot hits.
export function fitSupport(solve,baseline,full,plan,joints){
  if(!collisionWorse(full,baseline))return {fraction:1,geometry:full};
  const keys=[...new Set([...Object.keys(plan.applied).filter(k=>plan.applied[k].some(v=>Math.abs(v)>1e-7)),...Object.keys(plan.poseSpan||{}).filter(k=>plan.poseSpan[k]>.0001)])];
  let affected=influencing(keys,violatedSupports(full,baseline),joints);
  if(!affected.length)affected=keys;
  let weights=Object.fromEntries(keys.map(k=>[k,affected.includes(k)?0:1]));
  let geometry=solve(weights);
  if(collisionWorse(geometry,baseline)){
    // Root/sole compensation can move apparently unrelated branches.
    affected=keys;weights=Object.fromEntries(keys.map(k=>[k,0]));geometry=solve(weights);
  }
  // Try the coupled desired motion across the actual affected branch first.
  const span=ks=>Math.max(.05,...ks.flatMap(k=>[...(plan.applied[k]||[]).map(Math.abs),plan.poseSpan?.[k]||0]));
  const find=(group,from,to)=>{
    let lo=from,hi=to,valid=geometry;
    const test=v=>solve({...weights,...Object.fromEntries(group.map(k=>[k,v]))});
    const exact=test(to);
    if(!collisionWorse(exact,baseline))return [to,exact];
    while((hi-lo)*span(group)>.05){
      const mid=(lo+hi)/2,trial=test(mid);
      if(collisionWorse(trial,baseline))hi=mid;else{lo=mid;valid=trial;}
    }
    return [lo,valid];
  };
  if(affected.length){
    const [amount,g]=find(affected,0,1);for(const k of affected)weights[k]=amount;geometry=g;
  }
  // Independent remaining freedom can often be recovered after the
  // coordinated move. Stop when no joint improves by numerical angle
  // resolution; no task-count/pose-duration cutoff is introduced.
  let changed=true;
  while(changed){
    changed=false;
    for(const key of affected){
      const from=weights[key];if((1-from)*span([key])<=.05)continue;
      const [amount,g]=find([key],from,1);
      if((amount-from)*span([key])>.05){weights[key]=amount;geometry=g;changed=true;}
    }
  }
  return {fraction:weights,geometry:solve(weights)};
}

export function supportReceipt(g){
  if(!g)return null;
  const rows=Object.entries(g.measurements).map(([pair,clearance])=>{
    const [part,object]=pair.split('|');
    return {part,object,clearance,contact:clearance<=.002};
  });
  return {method:'native-body-capsules versus floor and authored soft/support volumes',floorClearance:g.floorClearance,
    supportClearance:g.supportClearance,contacts:rows.filter(r=>r.contact),
    clear:rows.filter(r=>!r.contact),unknown:['full tissue/furniture mesh contact','internal stress','balance and joint torque']};
}
export function geometry(joints,extra){
  const nodes={...joints,...extra},positions={},rotations={},localRotations={},seen=new Set();
  for(const [k,node] of Object.entries(nodes)){
    if(!node?.isObject3D||seen.has(node))continue;seen.add(node);
    positions[k]=node.getWorldPosition(V()).toArray();
    rotations[k]=node.getWorldQuaternion(Q()).normalize().toArray();
    localRotations[k]=node.quaternion.clone().normalize().toArray();
  }
  return {positions,rotations,localRotations};
}

// Actual authored component volumes, not a fictional solid overall table.
export function environmentReading(positions,shapes){
  const points=Object.fromEntries(Object.entries(positions).map(([k,v])=>[k,V().fromArray(v)])),samples={};
  for(const [a,b,r] of [...links,['Head','Head',.11],['HandL','HandL',.035],['HandR','HandR',.035]]){
    if(!points[a]||!points[b])continue;
    const A=points[a],B=points[b],length=A.distanceTo(B),steps=Math.max(1,Math.ceil(length/(r*.5)));
    let best={object:'floor',clearance:Math.min(A.y,B.y)-r};const contact=new Map();
    for(let n=0;n<=steps;n++){
      const p=A.clone().lerp(B,n/steps);
      if(p.y-r<=.002)contact.set('floor',Math.min(contact.get('floor')??Infinity,p.y-r));
      for(const shape of shapes){
        if(!shape.distance||!shape.bounds)continue;
        if(shape.bounds.distanceToPoint(p)-r>Math.max(.002,best.clearance))continue;
        const clearance=shape.distance(p)-r;
        if(clearance<best.clearance)best={object:shape.id,clearance};
        if(clearance<=.002)contact.set(shape.id,Math.min(contact.get(shape.id)??Infinity,clearance));
      }
    }
    samples[a+'-'+b]={...best,radius:r,contacts:[...contact].map(([object,clearance])=>({object,clearance})),status:contact.size?'collision-or-touch':'clear-of-measured-colliders'};
  }
  return {method:'measured native body capsule probes against authored component collision volumes',parts:samples,
    unknown:['force','pressure','unregistered wall/mesh geometry','internal tissue contact']};
}

// Existing native motorBones order; a learned skeletal network emits actual
// local rotations and native pelvis translation, not recorded frame data.
// Blend this base *before* Editor/JointPose and the tissue/cloth solver.
export function bodyTarget(state,bones,joints,plan,initial){
  const raw=state.nativeBodyPose;
  if(!Array.isArray(raw)||raw.length!==4*bones.length+3||!raw.every(Number.isFinite)||state.nativeBodyPosture!==state.posture)return null;
  const targets={},position=V().fromArray(raw,4*bones.length);
  for(let i=0;i<bones.length;i++){
    const key=bones[i],q=Q().fromArray(raw,4*i).normalize();
    const prior=initial.find(([b])=>b===joints[key]);if(!prior)continue;
    // Native elbow and knee flexion limits are physical rig limits.
    // The same authored total flexion maximum is used by JointPose.
    const maximum=key.startsWith('Forearm')?135:key.startsWith('Shin')?92:null;
    const angle=q.angleTo(Q())*180/Math.PI;
    if(maximum!==null&&angle>maximum){q.copy(Q().slerp(q,maximum/angle));plan.bodyConstraints[key]='native joint limit';}
    targets[key]=q;
    plan.poseSpan[key]=prior[2].angleTo(q)*180/Math.PI*(plan.bodyWeights[key]??1);
    if(key==='Pelvis')plan.poseSpan[key]=Math.max(plan.poseSpan[key],prior[1].distanceTo(position)*180);
  }
  return {raw,targets,position};
}
export function applyBodyTarget(joints,target,plan,fraction){
  if(!target)return;
  for(const [key,q] of Object.entries(target.targets)){
    const weight=(typeof fraction==='number'?fraction:(fraction[key]??1))*(plan.bodyWeights[key]??1);
    joints[key].quaternion.slerp(q,weight);
    if(key==='Pelvis')joints[key].position.lerp(target.position,weight);
  }
}
export function noteBodyConstraints(plan,target,fraction){
  if(!target)return {};
  for(const key of Object.keys(target.targets)){
    const weight=typeof fraction==='number'?fraction:(fraction[key]??1);
    if(weight<1&&plan.poseSpan[key]>.0001&&!plan.bodyConstraints[key])plan.bodyConstraints[key]='support collision';
  }
  return plan.bodyConstraints;
}

// Native rig's actual deformable tissue and garment contact solver readings.
// These are solver coefficients/contacts, not physiological muscle force or
// independent fat-layer pressure. Missing fields remain unavailable.
export function mechanicsReading(sim){
  let count=0,min=Infinity,max=-Infinity,square=0;
  for(const v of sim.strain||[])if(Number.isFinite(v)){count++;min=Math.min(min,v);max=Math.max(max,v);square+=v*v;}
  const stats=count?{samples:count,min,max,rms:Math.sqrt(square/count)}:null;
  const c=sim.contact15,h=sim.hair?.contact;
  return {tissue:{anchors:Number.isFinite(sim.n)?sim.n:null,dermisSolver:!!sim.dermis,
      nativeStrainCoefficients:stats,jointDrivenCoefficients:Array.from(sim.activation||[]).filter(Number.isFinite),
      explanation:'native joint-driven tissue/dermis response; independent muscle/fat pressure and torque are not measured'},
    nativeContact:{clothSolverHits:c&&Number.isFinite(c.hitCount)?c.hitCount:null,
      panels:c?Object.fromEntries(Object.entries(c.reports||{}).filter(([,v])=>Number.isFinite(v))):{},
      holds:c?Object.fromEntries(['L','R'].map(k=>[k,c.holds?.[k]?{surface:c.holds[k].id,distance:c.holds[k].distance??null,distanceUnit:'native solver space',probe:c.holds[k].probe??null}:null])):{},
      hairSolverHits:h&&Number.isFinite(h.hits)?h.hits:null,force:null}};
}
