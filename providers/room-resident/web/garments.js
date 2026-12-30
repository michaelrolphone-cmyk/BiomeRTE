import * as T from 'three';
import {wardrobeAttention} from './physical_attention.js';
import {relativeOccupancyStart,sampleOccupancy,limitOccupancy,occupancyParticleProjector} from './textile_occupancy.js';
import {patternWear,selected} from './ivory-cloud.js';
import {installNativePairedLower} from './native_paired_wardrobe.js';
import {installNativeFittedLower} from './native_fitted_runtime.js';
import {PRESETS} from './textile_presets.js';
import {authoredTube,beginShell,solveShell,endShell} from './textile_shell.js';
import {contactRasterizer,rasterCPU,cachedContact} from './compute_contact.js';
import catalog from './objects.json' with {type:'json'};

const looks=new Map(Object.values(catalog).filter(it=>it.look).map(it=>[it.outfit,it.look]));

// Capture access is only available on an explicitly private rig. A live
// state field cannot switch the enrolled solver into restoration mode.
const captureRigs=new WeakSet(),hostedRestoreRigs=new WeakSet();
// A fenced receiving host may mount retained material before taking
// authority. Unlike a studio rig, its next update must solve normally.
export async function withHostedRigRestore(body,state,install){
  const sim=body.hostedRestoreSimulation?.()?.sim;
  if(!sim||body.writing||captureRigs.has(sim)||hostedRestoreRigs.has(sim))
    throw RangeError('Missing exclusive hosted restore rig');
  hostedRestoreRigs.add(sim);
  try{
    await body.updateAsync(state,state.clock);
    return await install();
  }finally{hostedRestoreRigs.delete(sim)}
}
export async function bindCaptureRig(body,state){
  const sim=body.captureSimulation?.()?.sim;
  if(!sim||body.writing)throw RangeError('Missing private capture rig');
  captureRigs.add(sim);
  return body.updateAsync(state,state.clock);
}

export const motorBones=['Pelvis','Spine','Chest','Neck','Head',
  ...['L','R'].flatMap(side=>['UpperArm','Forearm','Hand','Thigh','Shin','Foot'].map(k=>k+side))];

const unit=.0024; // metres per Silk contact-space unit
const vec=(...args)=>new T.Vector3(...args);
const smooth=(a,b,t)=>T.MathUtils.smoothstep(t,a,b);
const on=(a,b,c,d,t)=>smooth(a,b,t)*(1-smooth(c,d,t));

// Preserve the authored body surface. The previous lining pipeline repainted
// Foundation, split its triangles as fabric and created four additional
// overlay meshes. The resident model already owns its appearance. Keep the
// original topology, skin weights, materials and collision triangles.
export function prepareBodySurface(list){
  for(const {o,k} of list){
    if(k!=='Foundation')continue;
    const g=o.geometry;
    if(g.attributes.color)g.setAttribute('edgeSample',g.attributes.color);
    // Identity mapping retains stable authored triangle IDs for contact and export.
    if(g.index&&!g.userData.sourceTriangles)
      g.userData.sourceTriangles=Uint32Array.from({length:g.index.count/3},(_,i)=>i);
  }
}

// A composite outfit refers to individual, authored patterns rather than new
// fabricated meshes. Build combinations from the rig's real preset membership.
// Separate catalog identity from its underlying native mesh group.
// The same complete look is recovered when its two identities match.
export function outfitIdentities(key){
  const look=looks.get(key);
  if(look&&look.leg!=='unitard'&&look.top!=='Swim'&&look.bottom!=='Swim')return {top:key,bottom:key};
  if(typeof key==='string'&&key.startsWith('Custom~')){
    const [,top,bottom]=key.split('~');return {top,bottom};
  }
  if(key==='Short')return {top:'Pink',bottom:'Short'};
  if(['Pink','Blush','Berry','Stripe','Ivory','Sport','Studio'].includes(key))return {top:key,bottom:key};
  return null;
}
export function wardrobeMaterial(key,part){
  const look=looks.get(outfitIdentities(key)?.[part]??key);
  return PRESETS[look?.fabrics?.[part]]??PRESETS.wardrobe;
}
export function outfitSlots(key){
  const look=looks.get(key);
  if(look)return {top:look.top,bottom:look.bottom,custom:true};
  if(typeof key==='string'&&key.startsWith('Custom~')){
    const {top,bottom}=outfitIdentities(key);
    return {top:looks.get(top)?.top??top,bottom:looks.get(bottom)?.bottom??bottom,custom:true};
  }
  return {top:key==='Short'?'Pink':key,bottom:key,custom:false};
}
const sharedGroup=key=>key==='Sport'||key==='Studio';
function patternParts(wardrobe,pattern,upper){
  if(pattern==='none')return [];
  const parts=wardrobe[pattern];if(!parts)return [];
  // Actual native Sport and Base groups each contain independently labeled
  // jersey and fitted-short objects, not a fictitious segmented leotard.
  return sharedGroup(pattern)?parts:upper?parts.slice(0,1):parts.slice(1);
}
export function ensureWardrobeCombination(wardrobe,key){
  if(Object.hasOwn(wardrobe,key))return wardrobe[key];
  if(typeof key!=='string'||!key.startsWith('Custom~'))return;
  const ids=outfitIdentities(key),{top,bottom}=outfitSlots(key);
  if(!ids||[top,bottom].includes('Swim')||!['none',...Object.keys(wardrobe)].includes(top)||!['none',...Object.keys(wardrobe)].includes(bottom))return;
  return wardrobe[key]=[...new Set([...patternParts(wardrobe,top,true),...patternParts(wardrobe,bottom,false)])];
}
export function expandWardrobe(wardrobe){
  const presets=Object.keys(wardrobe).filter(k=>!k.startsWith('Custom~')&&!looks.has(k)&&wardrobe[k].length>1);
  // Preserve legacy eagerly enrolled combinations used by existing rigs.
  // Newly styled pairs are resolved lazily when selected.
  for(const top of ['none',...presets])for(const bottom of ['none',...presets])ensureWardrobeCombination(wardrobe,'Custom~'+top+'~'+bottom);
  for(const [key,{top,bottom}] of looks){
    if(!wardrobe[top]||!wardrobe[bottom])continue;
    wardrobe[key]=top===bottom?[...wardrobe[top]]:[...new Set([...patternParts(wardrobe,top,true),...patternParts(wardrobe,bottom,false)])];
  }
  return wardrobe;
}
// Visibility must distinguish two real mesh objects inside a shared native
// group. All other authored groups retain their existing membership.
export function wardrobeItemVisible(wardrobe,it,upperKey,lowerKey=upperKey){
  if(!['Sport','Base'].includes(it.k))return true;
  const upper=upperPanel(it),pattern=outfitSlots(upper?upperKey:lowerKey)[upper?'top':'bottom'];
  return patternParts(wardrobe,pattern,upper).includes(it.k);
}
export function wardrobeMixedLayers(wardrobe,upperKey,lowerKey){
  return [...new Set([...patternParts(wardrobe,outfitSlots(upperKey).top,true),...patternParts(wardrobe,outfitSlots(lowerKey).bottom,false)])];
}
function solverGroup(kit,item,triangle,outfit){
  const {top,bottom,custom}=outfitSlots(outfit);
  if(item.k==='Band')return bottom==='Short'?'fittedShorts':'pants';
  if(item.k==='Cargo'){
    for(const [name,count] of item.labels){
      if(triangle<count)return /sock/i.test(name)?'socks':'pants';
      triangle-=count;
    }
  }
  const source=custom?(upperPanel(item)?top:bottom):outfit;
  return kit.groupFor(item,source);
}

function cuffSide(item,triangle){
  if(!item.id.startsWith('Pullover_Arm'))return;
  for(const [label,count] of item.labels??[]){
    if(triangle<count)return /^(?:Ribbed cuff|Wrist binding|Cuff stitching)\.([LR])$/.exec(label)?.[1];
    triangle-=count;
  }
}

function pick(kit,sim,outfit,command,camera,occluders){
  const active=new Map(),blocked=[];
  const collect=o=>{
    if(!o.isMesh||!o.material||o.material.visible===false||
        (o.material.transparent&&o.material.opacity<.05))return;
    if(o.isSkinnedMesh)o.boundingSphere=null;
    blocked.push(o);
  };
  for(const item of sim.list){
    if(!item.o.visible)continue;
    if(item.cloth&&item.freeWorld)active.set(item.o,item);
    else collect(item.o);
  }
  for(const o of occluders)o?.traverseVisible?.(collect);
  const shapes=[...active.keys()];
  if(!shapes.length)return;
  const ray=new T.Raycaster();
  ray.near=camera.near;ray.far=camera.far;
  const {x,y,id}=command;
  const px=2/Math.max(200,command.width||512),py=2/Math.max(200,command.height||512);
  const inverse=sim.root.matrixWorld.clone().invert();
  const localCamera={
    getWorldDirection:v=>camera.getWorldDirection(v).transformDirection(inverse),
    getWorldPosition:v=>camera.getWorldPosition(v).applyMatrix4(inverse)
  };
  // Resolve fine hems, straps and side seams on the handset. Check the
  // closest visible surface independently at each sample in the disc.
  const radius=command.observer||command.pointerType==='touch'?4:2.5;
  const rays=[[0,0],[0,radius],[radius,0],[-radius,0],[0,-radius],
    [-radius,radius],[radius,radius],[-radius,-radius],[radius,-radius]];
  if(outfitSlots(outfit).top==='Blush')rays.push([0,6],[0,-6],[6,0],[-6,0]);
  let cuff;
  for(const [dx,dy] of rays){
    ray.setFromCamera({x:x+px*dx,y:y+py*dy},camera);
    const hit=ray.intersectObjects(shapes,false)[0];
    if(!hit)continue;
    const item=active.get(hit.object);
    hit.faceIndex=item.o.geometry.userData.sourceTriangles?.[hit.faceIndex]??hit.faceIndex;
    const offset=Math.max(Math.abs(dx),Math.abs(dy));
    if(offset>radius&&!item.id.startsWith('Pullover_Arm'))continue;
    if(offset>6&&(item!==cuff||!cuffSide(item,hit.faceIndex)))continue;
    const blocker=ray.intersectObjects(blocked,false)[0];
    if(blocker&&blocker.distance+.004<hit.distance){
      // A wrist can fill the projected opening. Search the visible rim
      // within a fingertip only when this cuff's own hand covers its center.
      // Every extra sample must pass the same depth and binding checks.
      if(!offset&&outfitSlots(outfit).top==='Blush'){
        const side=cuffSide(item,hit.faceIndex);
        if(side&&blocker.object.name==='Surface_Hand'+side){
          cuff=item;
          rays.push([8,0],[-8,0],[0,8],[0,-8]);
        }
      }
      continue;
    }
    const group=item.sewn?.m.id??solverGroup(kit,item,hit.faceIndex,outfit);
    hit.point.applyMatrix4(inverse);
    // The newer material mapping resolves a barycentric triangle sample
    // back to one pattern and region, even on overlapping folds. The grip
    // must already be active when the leg solver chooses its drag plane.
    const binding=!item.sewn&&(sim.pairedLower?.owns(item)?sim.pairedLower.binding(item,hit):kit.materialPoint?.(sim,item,group,hit));
    if(!item.sewn&&kit.materialPoint&&!binding)continue;
    const spot=hit.point.clone().divideScalar(unit);
    // A screen drag on worn cloth pulls along its material surface, not
    // through the body just because the viewing camera is oblique. Resolve
    // the actual picked face normal in the same local frame as the solver.
    const normal=hit.face?.normal?.clone().applyMatrix3(
      new T.Matrix3().getNormalMatrix(inverse.clone().multiply(item.o.matrixWorld))).normalize();
    if(normal&&normal.dot(localCamera.getWorldPosition(vec()).sub(hit.point))<0)normal.negate();
    if(item.sewn){
      const {a,b,c}=hit.face,ids=[a,b,c],nodes=ids.map(k=>item.sewn.m.p[k]);
      const w=new T.Triangle(...nodes).getBarycoord(hit.point,vec());if(!w)continue;
      const patch=ids.map((k,j)=>({i:3*k,weight:w.getComponent(j),offset:nodes[j].clone().divideScalar(unit).sub(spot)}));
      sim.contact15.pointer={hit:{patch,id:group},cursor:spot.clone(),prev:spot.clone()};
    }else if(!sim.contact15.setPointer(group,spot,binding))continue;
    const plane=item.sewn?new T.Plane().setFromNormalAndCoplanarPoint(localCamera.getWorldDirection(vec()),hit.point):kit.dragPlane(localCamera,hit,item,sim);
    ray.setFromCamera({x,y},camera);
    const origin=ray.ray.applyMatrix4(inverse).intersectPlane(plane,vec());
    if(origin){
      // A closed sleeve can bunch along the limb up to its actual sewn
      // shoulder attachment, but the cuff cannot be pulled past that seam
      // by treating a screen displacement as infinite elastic material.
      const sleeve=/^Pullover_Arm([LR])/.exec(item.id);
      const attachment=sleeve&&sim.weave?.outer?.garments[0]?.arms?.both[sleeve[1]==='L'?0:1];
      return {id,plane,origin,spot,normal,attachment};
    }
    sim.contact15.drop();
  }
}

// Solve a two-segment reach with the current limb lengths. A pinch target
// places the fingers, never a reserved vertex on the garment. Capture and
// slippage remain entirely with the cloth contact solver.
function reach(joints,side,target,pole,direction,amount,grip,inward){
  const sign=side==='L'?1:-1;
  const upper=joints['UpperArm'+side],fore=joints['Forearm'+side],hand=joints['Hand'+side];
  const start=upper.getWorldPosition(vec()),a=fore.position.length(),b=hand.position.length();
  const aim=new T.Quaternion().setFromUnitVectors(vec(0,-1,0),direction.normalize());
  if(inward){
    // A finger direction alone leaves wrist roll unspecified. Keep the
    // palm toward the cloth so the wrist approaches from outside.
    const y=direction.clone().negate(),x=vec().crossVectors(y,inward);
    if(x.lengthSq()>1e-8){
      x.normalize();
      aim.setFromRotationMatrix(new T.Matrix4().makeBasis(x,y,vec().crossVectors(x,y)));
    }
  }
  const center=vec(-sign*(14+2*grip),-40+13*grip,14-3*grip).multiplyScalar(unit).applyQuaternion(aim);
  const v=target.clone().sub(center).sub(start);
  const d=T.MathUtils.clamp(v.length(),Math.abs(a-b)+.002,a+b-.003);
  v.normalize();
  const along=(a*a+d*d-b*b)/(2*d);
  const elbow=v.clone().multiplyScalar(along).addScaledVector(
    pole.addScaledVector(v,-pole.dot(v)).normalize(),Math.sqrt(Math.max(0,a*a-along*along)));
  const down=vec(0,-1,0);
  const u=new T.Quaternion().setFromUnitVectors(down,elbow.clone().normalize());
  const f=new T.Quaternion().setFromUnitVectors(down,v.multiplyScalar(d).sub(elbow).normalize());
  const q=upper.parent.getWorldQuaternion(new T.Quaternion()).invert().multiply(u);
  const local=u.clone().invert().multiply(f);
  upper.quaternion.slerp(q,amount);
  fore.quaternion.slerp(local,amount);
  joints['Elbow'+side].quaternion.slerp(new T.Quaternion().slerp(local,.5),amount);
  hand.quaternion.slerp(f.invert().multiply(aim),amount);
}

function pull(sim,target,t){
  const j=sim.joints,c=sim.contact15;
  const weight=on(.02,.25,.74,.99,t),grip=on(.235,.32,.69,.76,t);
  const lift=smooth(.36,.65,t);
  const pelvis=j.Pelvis.getWorldPosition(vec());
  const cuff=target.endsWith('_cuff');
  const side=target==='left_cuff'?'L':'R',s=side==='L'?1:-1;
  function grasp(k,goal,direction){
    const sign=k==='L'?1:-1;
    reach(j,k,goal,vec(sign,-.6,-.5),direction,weight,grip);
    const edits=j.digitEdits;
    for(const finger of ['Index','Middle','Ring','Little']){
      edits[finger+k].splice(0,3,24*grip,46*grip,27*grip);
    }
    edits['Thumb'+k].splice(0,2,32*grip,17*grip);
    c.intent[k]=t>=.29&&t<.71?lift:null;
  }
  if(cuff){
    // Offer the sleeve across the front of the body. The other hand follows
    // the forearm axis from the opening to the elbow, then lets go.
    const offered=pelvis.clone().add(vec(-s*.05,.13,.29));
    reach(j,side,offered,vec(s,-.8,-.5),vec(-s,.21,.17),on(0,.18,.8,1,t),0);
    const wrist=j['Hand'+side].getWorldPosition(vec());
    const elbow=j['Forearm'+side].getWorldPosition(vec());
    const axis=elbow.sub(wrist).normalize();
    const goal=wrist.addScaledVector(axis,.019+.13*lift).add(vec(0,.023,.025));
    grasp(side==='L'?'R':'L',goal,vec(s*.7,-.6,-.3));
  }else{
    // Aim at a waist seam measured from the current hip, clear of the arm.
    for(const k of ['L','R']){
      const sign=k==='L'?1:-1;
      const goal=pelvis.clone().add(vec(sign*.085,.036+.052*lift,.072+.018*Math.sin(Math.PI*lift)));
      grasp(k,goal,vec(-sign*.5,-.8,-.35));
    }
  }
  j.Head.quaternion.multiply(new T.Quaternion().setFromAxisAngle(vec(1,0,0),.33*weight));
}

// Mean seam positions in the adjacent joint frame, in 2.4 mm solver units.
// Measured on Tempo at frame 540 after 35 gravity steps at 30 Hz, then
// refined on the Room rig after 120 idle ticks with and without a phone. The flat
// sewing pattern is a poor zero: for instance, the Berry hem hangs ~46 mm
// below its unweighted cut. These references never move any cloth.
const neutral={
  //                   hem (chest)   waist (hips)   strap (chest y, |x|)   cuff
  Pink:   {hem:-45,waist:21,strap:[103,38],leg:-164},
  Short:  {hem:-45,waist:22,strap:[103,38]},
  Ivory:  {hem:-52,waist:20,strap:[92,53],leg:-166},
  Berry:  {hem:-60,waist:18,strap:[91,53],leg:-161},
  Stripe: {hem:-58,waist:20,strap:[91,52],leg:-165},
  Swim:   {strap:[109,18]},
  Blush:  {hem:-60,waist:30,sleeve:-105},
  Studio: {hem:-83,waist:32},
  Sport:  {hem:-83,waist:33}
};

// Follow the same material samples regardless of folding, tilt, or which
// side of the body they end up on. Strap identity comes from the pattern.
function seamMap(sim,outfit,pieces){
  const slots=outfitSlots(outfit),top=neutral[slots.top],bottom=neutral[slots.bottom];
  const ref=slots.custom?{hem:top?.hem,strap:top?.strap,sleeve:top?.sleeve,waist:bottom?.waist,leg:bottom?.leg}:neutral[outfit],regions=[];
  if(!ref)return regions;
  for(const it of sim.list){
    const {source,labels}=it;
    if(!it.cloth||!pieces.includes(it.k)||!source||!labels||(['Sport','Base'].includes(it.k)&&!it.o.visible))continue;
    let start=0;
    for(const [j,[label,,count]] of labels.entries()){
      const marked=it.sewn?.regions[j].ids;
      const first=marked?.[0]??start;
      start+=count;
      const side=label.endsWith('.L')?'L':label.endsWith('.R')?'R':source[first*3]>0?'L':'R';
      const prefix=side==='L'?'left_':'right_';
      let target,joint,y,x=0;
      if(/^(Strap|Shoulder tape)/.test(label)&&ref.strap){
        target=prefix+'strap';joint='Chest';[y,x]=ref.strap;
      }else if(/^(Elastic waist|Waistband|Band)$/.test(label)){
        target='waist';joint='Pelvis';y=ref.waist;
      }else if(/^(Bound edge|Turned hem|Hem channel|Studio jersey)$/.test(label)){
        target='hem';joint='Chest';y=ref.hem;
      }else if(label.startsWith('Wrist binding')){
        target=prefix+'cuff';joint='Forearm'+side;y=ref.sleeve;
      }else if(label==='Cuff'||label.startsWith('Trouser hem')){
        target=prefix+'trouser_cuff';joint='Shin'+side;y=ref.leg;
      }
      if(!Number.isFinite(y)||!sim.joints?.[joint])continue;
      const ids=[];
      for(let k=0;k<(marked?.length??count);k++){
        const i=marked?marked[k]:first+k;
        const h=source[i*3+1]/unit;
        if(x&&h<545||target==='hem'&&h>(label==='Studio jersey'?380:470))continue;
        ids.push(i*3);
      }
      if(ids.length){
        const n=Math.min(96,ids.length);
        const samples=Array.from({length:n},(_,i)=>ids[Math.floor((i+.5)*ids.length/n)]);
        regions.push({it,target,joint,y,x,side,samples,points:samples.map(()=>vec())});
      }
    }
  }
  return regions;
}

function measure(sim,regions){
  const offsets={},seams=new Map(),inverse=new T.Matrix4();
  for(const region of regions){
    const {it,target,joint,y,x,side,samples,points}=region;
    if(!it.o.visible||!it.freeWorld)continue;
    const bone=sim.joints[joint];
    inverse.copy(bone.matrixWorld).invert();
    const mean=vec();
    for(let i=0;i<samples.length;i++){
      points[i].fromArray(it.freeWorld,samples[i]).multiplyScalar(unit).applyMatrix4(inverse);
      mean.add(points[i]);
    }
    mean.divideScalar(points.length);
    const up=Math.round(1000*(mean.y-y*unit));
    const outward=x?Math.round(1000*((side==='L'?1:-1)*mean.x-x*unit)):0;
    if(![up,outward].every(Number.isFinite))continue;
    offsets[target]=[up||0,outward||0];
    seams.set(target,{joint,points,mean,side,it});
  }
  return {offsets,seams};
}

// Pick an exposed point on the measured fold. Track it during approach
// only. Following it after capture would accumulate the requested travel
// once per frame and hide misses from the resident.
function contactPoint(seam,hand,strap,shorts){
  const sign=hand==='L'?1:-1;
  const aim=seam.mean.clone();
  if(seam.joint==='Chest'||seam.joint==='Pelvis'){
    // Grip the upper side of the elastic casing, where a lift also carries
    // the back panel. The nearest sample stays on the actual slipped band.
    if(shorts){aim.x=sign*.24;aim.y+=.04}
    else if(!strap)aim.x=sign*.084;
    aim.z+=.10;
    if(strap)aim.y-=.025;
  }else{
    aim.x+=sign*.032;aim.z+=.055;
  }
  let nearest,dist=Infinity;
  for(const p of seam.points){
    const d=p.distanceToSquared(aim);
    if(d<dist){nearest=p;dist=d}
  }
  return nearest.clone();
}

function correct(kit,sim,state,t,plan){
  const {target,fitDelta,fitHand}=state.fitMotion??state;
  const {phoneHeld}=state;
  const {side,joint}=plan.seam;
  const strap=target.endsWith('_strap'),leg=target.endsWith('_trouser_cuff');
  const sleeve=!leg&&target.endsWith('_cuff');
  const opposite=side==='L'?'R':'L';
  const requested=fitHand??(strap?opposite:leg?side:sleeve?opposite:'both');
  if((phoneHeld&&(requested!=='R'||leg||sleeve))||(leg&&requested!==side)||
      (sleeve&&requested!==opposite)||(strap&&requested==='both'))return;
  const hands=requested==='both'&&!strap?['L','R']:[requested];
  const delta=fitDelta??[6,-8];
  if(!Array.isArray(delta)||delta.length!==2||!delta.every(Number.isFinite))return;
  const shorts=target==='waist'&&outfitSlots(state.outfit).bottom==='Short';
  const weight=on(.01,leg?.285:.15,leg?.73:.85,.99,t);
  const grip=shorts?on(.18,.26,.8,.88,t):on(.235,.32,.68,.77,t);
  const lift=shorts?smooth(.39,.61,t):smooth(.36,.64,t),j=sim.joints;
  const close=shorts?.27:.29,release=shorts?.8:.71;
  if(leg){
    // Use the kit's planted-foot crouch, stopping before the long cuff pull.
    kit.poseReach(sim,1.2*on(0,.29,.71,1,t),side,'pants');
  }else if(sleeve){
    const s=side==='L'?1:-1;
    const offer=j.Pelvis.getWorldPosition(vec()).add(vec(-s*.05,.13,.29));
    reach(j,side,offer,vec(s,-.8,-.5),vec(-s,.21,.17),on(0,.2,.8,1,t),0);
  }
  const base=j[joint],frame=base.getWorldQuaternion(new T.Quaternion());
  // The elastic casing stretches locally before the rest of the band
  // follows. Allow extra finger travel for that stretch on an upward tug.
  const up=T.MathUtils.clamp(delta[0],-32,32)*(shorts&&delta[0]>0?.002:.001);
  const out=strap?T.MathUtils.clamp(delta[1],-32,32)*.001*(side==='L'?1:-1):0;
  for(const hand of hands){
    if(hand!=='L'&&hand!=='R')continue;
    const sign=hand==='L'?1:-1;
    if(t<close||!plan[hand])plan[hand]=contactPoint(plan.seam,hand,strap,shorts);
    const local=plan[hand].clone().add(vec(out*lift,up*lift,.004+(shorts?.012:.005)*Math.sin(Math.PI*lift)));
    const goal=local.applyQuaternion(frame).add(base.getWorldPosition(vec()));
    if(!leg){
      // Clear the torso on the way up and on withdrawal. Interpolating arm
      // rotations straight to a cross-body pinch can sweep through the shirt.
      const chest=j.Chest;
      const free=vec(sign*.19,strap?.015:-.12,sleeve?.35:.205)
        .applyQuaternion(chest.getWorldQuaternion(new T.Quaternion())).add(chest.getWorldPosition(vec()));
      goal.lerp(free,1-(shorts?on(.045,.24,.8,.96,t):on(.065,.29,.71,.935,t)));
    }
    const direction=strap?vec(-sign*.7,.65,-.36):leg?vec(-sign*.14,-1,-.28):vec(-sign*.56,-.79,-.31);
    const pole=strap?vec(sign*.6,-1,.52):vec(sign,-.4,leg?.4:-.58);
    if(sleeve)direction.set(-sign*.7,-.6,-.3);
    else if(!leg){direction.applyQuaternion(frame);pole.applyQuaternion(frame)}
    reach(j,hand,goal,pole,direction,weight,grip,strap?vec(0,0,-1).applyQuaternion(frame):null);
    const edits=sim.joints.digitEdits;
    const closeDigits=(name,angles)=>{
      const digit=edits[name+hand];
      angles.forEach((v,i)=>{digit[i]=T.MathUtils.lerp(digit[i],v*grip,weight)});
    };
    for(const finger of ['Index','Middle','Ring','Little'])closeDigits(finger,[24,46,27]);
    closeDigits('Thumb',[32,17]);
    sim.contact15.intent[hand]=t>=close&&t<release?lift:null;
  }
  if(!leg&&!state.fitMotion)j.Head.quaternion.multiply(new T.Quaternion().setFromAxisAngle(vec(1,0,0),(strap?.12:.27)*weight));
}

function gesture(kit,sim,state,t,plan){
  const c=sim.contact15;
  c.intent={L:null,R:null};
  c.reaching=!!state.fitMotion||state.action==='adjust'||state.action==='change';
  if(!c.reaching)return;
  const {action,target}=state;
  if(state.fitMotion||action==='adjust'&&(state.fitDelta||target?.endsWith('_strap'))){
    if(plan?.seam&&!plan.cancelled)correct(kit,sim,state,state.fitMotion?.progress??t,plan);
    return;
  }
  if(state.phoneHeld)return;
  if(action==='adjust'&&['waist','left_cuff','right_cuff'].includes(target)){
    pull(sim,target,t);
    return;
  }
  const changing=action==='change';
  // The kit plants both feet and locates each reachable trouser opening
  // on the live cloth before closing the corresponding hand.
  const leg=action==='adjust'&&({
    left_trouser_cuff:'L',right_trouser_cuff:'R',both_trouser_cuffs:'both'
  })[target];
  const side=leg||(changing&&t<.55?'R':'both');
  const time=changing?(t<.55?t/.55:(t-.55)/.45)*4:t*4;
  const aim=leg?'pants':changing&&t<.55||target==='smooth'?'strap':'hem';
  kit.poseReach(sim,time,side,aim);
  c.intent=kit.reachGrip(time,side,aim);
}

// Distribute the bend below the waistband over several rows. The native
// trouser solver builds its constraints on first wear. Tune the existing
// vertical bend springs only, leaving seams, hems and grip targets free.
function supportTrouserDrape(pattern){
  const {dist,P,panels}=pattern;
  if(!dist||!P||dist.length%5||!panels)return;
  const springs=dist.slice();
  for(let i=0;i<springs.length;i+=5){
    const a=springs[i],b=springs[i+1];
    if(springs[i+4]!==2||Math.abs(P[a+1]-P[b+1])*unit<.025)continue;
    const y=(P[a+1]+P[b+1])*.5*unit;
    springs[i+3]+=.19*on(.56,.71,.86,.93,y);
  }
  pattern.dist=springs;
  // Reserve a layer of fabric over the moving belt. The panel binding
  // stores a normal offset for each render vertex in solver units.
  for(const {attr,data} of panels){
    if(!attr||!data||data.length!==attr.length*2)continue;
    for(let k=0;k<attr.length;k+=4){
      if(data[2*k+7]===2)continue; // socks
      attr[k]+=1.4*smooth(.77,.89,data[2*k+1]*unit);
    }
  }
}

// Recover the native knit's closed transverse rings from its sewn edge
// graph. The first tape attachment marks the end of the continuous tube.
// This is the enrolled material layout, not an outfit-name assumption.
function upperTubeTopology(g){
  const count=Math.min(...g.seams.map(s=>s[0]))/3;
  let wrap=-1,first=0;
  for(let i=0;i<g.edges.length;i+=5){
    const a=g.edges[i],b=g.edges[i+1],gain=g.edges[i+3];
    if(a===0&&b===3)first=gain;
    if(b===0&&gain===first&&a>3){wrap=a;break}
  }
  const width=wrap/3+1;
  if(!Number.isInteger(width)||width<3||count%width)return null;
  return {start:0,width,rows:count/width};
}
function outerTubeTopology(g){
  const a=g.panels?.[0];
  return a&&a.region===0&&a.w>=3&&a.h>=2?{start:a.start,width:a.w,rows:a.h}:null;
}
function hull2(points){
  if(points.length<3)return [];
  points.sort((a,b)=>a[0]-b[0]||a[1]-b[1]);
  const cross=(o,a,b)=>(a[0]-o[0])*(b[1]-o[1])-(a[1]-o[1])*(b[0]-o[0]);
  const lo=[],hi=[];
  for(const p of points){while(lo.length>1&&cross(lo.at(-2),lo.at(-1),p)<=0)lo.pop();lo.push(p)}
  for(let i=points.length-1;i>=0;i--){const p=points[i];while(hi.length>1&&cross(hi.at(-2),hi.at(-1),p)<=0)hi.pop();hi.push(p)}
  return lo.slice(0,-1).concat(hi.slice(0,-1));
}
// One open tube encloses both legs. Tension around an actual cross-section
// spans its convex outer support rather than threading between two limbs.
// The only correction is unilateral contact for the ring; the hem is open
// and has no prescribed radius, world-space anchor, or fixed dress pose.
function hemReachesPelvis(sim,p,material){
  const t=material.topology;
  if(!t||material.length<=1||!p||t.start+t.rows*t.width*3>p.length)return false;
  const y=(a,row)=>{let sum=0;for(let c=0;c<t.width;c++)sum+=a[t.start+3*(row*t.width+c)+1];return sum/t.width;};
  const a=y(material.rest,0),b=y(material.rest,t.rows-1);
  const high=y(p,a>b?0:t.rows-1),length=Math.abs(b-a)*material.length;
  const pelvis=sim.joints.Pelvis.getWorldPosition(vec()).applyMatrix4(sim.root.matrixWorld.clone().invert()).divideScalar(unit);
  return high-length<pelvis.y;
}
function settleOpenHem(sim,p,v,material,group){
  const {start,width,rows}=material.topology,rest=material.rest,factors=material.factors;
  if(rows<2||start+rows*width*3>p.length)return false;
  const row=(r,c)=>start+3*(r*width+c),mean=(a,r)=>{let y=0;for(let c=0;c<width;c++)y+=a[row(r,c)+1];return y/width;};
  // Derive native ring orientation from the authored material.
  const reversed=mean(rest,0)>mean(rest,rows-1),at=(r,c)=>row(reversed?rows-1-r:r,c);
  const center=(a,r)=>{const q=[0,0,0];for(let c=0;c<width;c++)for(let j=0;j<3;j++)q[j]+=a[at(r,c)+j]/width;return q};
  const high=center(p,rows-1),requested=(center(rest,rows-1)[1]-center(rest,0)[1])*factors[1];
  const pelvis=sim.joints.Pelvis.getWorldPosition(vec()).applyMatrix4(sim.root.matrixWorld.clone().invert()).divideScalar(unit);
  // Only the actual newly extended material beyond the posed pelvis needs
  // this open-lower-body contact model. Normal shirts use their native solve.
  if(high[1]-requested>=pelvis.y)return false;
  const gravity=vec(0,1,0).transformDirection(sim.root.matrixWorld.clone().invert());
  const axis=vec(0,1,0).transformDirection(sim.joints.Chest.matrixWorld).transformDirection(sim.root.matrixWorld.clone().invert());
  const support=Math.max(0,axis.dot(gravity));
  if(!support)return false; // lying sideways uses native gravity/contact.
  // A ring's requested drop is actual material length, not a fixed anatomical
  // pose. Resist excessive compression along the gravity direction between
  // material neighbours, distributing the reaction across both endpoints.
  for(let pass=0;pass<5;pass++){
    for(let k=0;k<rows-1;k++){
      const r=rows-2-k;
      for(let c=0;c<width;c++){
        const a=at(r,c),b=at(r+1,c);
        const dx=p[b]-p[a],dy=p[b+1]-p[a+1],dz=p[b+2]-p[a+2];
        const length=Math.hypot((rest[b]-rest[a])*factors[0],(rest[b+1]-rest[a+1])*factors[1],(rest[b+2]-rest[a+2])*factors[2]);
        const axial=dx*gravity.x+dy*gravity.y+dz*gravity.z;
        const transverse=dx*dx+dy*dy+dz*dz-axial*axial;
        const drop=Math.sqrt(Math.max(0,length*length-transverse));
        if(axial>=drop)continue;
        // Gravity unloads a compressed hanging panel downward; do
        // not push the supported shoulder/neckline upward to stretch it.
        const correction=(drop-axial)*.8*support;
        for(let j=0;j<3;j++)p[a+j]-=gravity.getComponent(j)*correction;
      }
    }
  }
  supportOpenRows(sim,p,v,rest,at,rows,width,pelvis.y,group.gaps?.panel??1);
  return true;
}

// Contact support uses the posed physical body and the underlying solver's
// accepted material envelope, not the postprocessed visibility mesh. The
// chart is a closed ring; when penetrating, its connected material chooses
// a consistent exterior sector instead of independently taking opposite
// nearest exits. Exterior material remains free.
export function supportOpenRows(sim,p,v,rest,at,rows,width,pelvisY,gap,whole=false,requiredSides=3){
  const center=(a,r)=>{const q=[0,0,0];for(let c=0;c<width;c++)for(let j=0;j<3;j++)q[j]+=a[at(r,c)+j]/width;return q};
  const centers=Array.from({length:rows},(_,r)=>center(p,r));
  const B=sim.fabric.B,panels=sim.fabric.base,bands=Array.from({length:rows},()=>[]),oppositeBands=Array.from({length:rows},()=>[]),sides=new Uint8Array(rows);
  const activeRows=centers.map((c,r)=>(whole||c[1]<pelvisY)?r:-1).filter(r=>r>=0);
  if(!activeRows.length)return;
  const intervals=centers.map((center,r)=>{
    let lo=Infinity,hi=-Infinity;for(let c=0;c<width;c++){const y=p[at(r,c)+1];lo=Math.min(lo,y);hi=Math.max(hi,y)}
    const before=centers[Math.max(0,r-1)][1],after=centers[Math.min(rows-1,r+1)][1];
    return [Math.min(lo,center[1]-Math.abs(center[1]-before)*.5),Math.max(hi,center[1]+Math.abs(after-center[1])*.5)];
  });
  let offset=0;
  for(const [it,n] of panels){
    let first=0;
    for(const [label,,count] of it.labels??[]){
      const match=(requiredSides===3?/^(?:Skin|Covered|Pelvic foundation)\.([LR])(?: upper)?$/:/^(?:Skin|Covered|Pelvic foundation|Foot contour)\.([LR])(?: upper)?$/).exec(label);
      const side=match?.[1]==='L'?1:match?.[1]==='R'?2:0;
      const torso=whole&&/^(?:Midriff|Torso foundation)$/.test(label);
      if(side||torso)for(let i=first;i<first+count;i++){
        const q=12*(offset+i),y=B[q+1];if(!whole&&y>pelvisY+4)continue;
        for(const r of activeRows)if(y>=intervals[r][0]&&y<=intervals[r][1]){
          if((side&requiredSides)||(torso&&requiredSides===3)){bands[r].push([B[q],B[q+2]]);sides[r]|=torso?3:side;}else if(side)oppositeBands[r].push([B[q],B[q+2]]);
        }
      }
      first+=count;
    }
    offset+=n;
  }
  // Native particle-driven material, before the exterior render oracle.
  // Its real outer contour remains a valid layered support.
  for(const it of sim.list)if(it.cloth&&it.o.visible&&!upperPanel(it)&&it.garmentSupport){
    const xyz=it.garmentSupport;
    for(let i=0;i<xyz.length;i+=3){const y=xyz[i+1];if(!whole&&y>pelvisY+4)continue;
      for(const r of activeRows)if(y>=intervals[r][0]&&y<=intervals[r][1]){
        if(requiredSides!==3&&oppositeBands[r].length){
          const nearest=values=>values.reduce((d,q)=>Math.min(d,(q[0]-xyz[i])**2+(q[1]-xyz[i+2])**2),Infinity);
          if(nearest(oppositeBands[r])<nearest(bands[r]))continue;
        }
        bands[r].push([xyz[i],xyz[i+2]]);
      }
    }
  }
  for(const r of activeRows){
    if((sides[r]&requiredSides)!==requiredSides)continue;
    const hull=hull2(bands[r]);if(hull.length<3)continue;
    const x=hull.reduce((a,b)=>a+b[0],0)/hull.length,z=hull.reduce((a,b)=>a+b[1],0)/hull.length;
    const restCenter=center(rest,r);
    const outer=(dx,dz)=>{
      let d=0;
      for(let j=0;j<hull.length;j++){
        const a=hull[j],b=hull[(j+1)%hull.length],ex=b[0]-a[0],ez=b[1]-a[1],ax=a[0]-x,az=a[1]-z,det=dx*ez-dz*ex;
        if(Math.abs(det)<1e-9)continue;
        const t=(ax*ez-az*ex)/det,u=(ax*dz-az*dx)/det;
        if(t>=0&&u>=0&&u<=1)d=Math.max(d,t);
      }
      return d+gap;
    };
    const angles=[],distances=[],inside=[];let sin=0,cos=0;
    for(let c=0;c<width;c++){
      const i=at(r,c),dx=p[i]-x,dz=p[i+2]-z,old=Math.hypot(dx,dz);
      const restAngle=Math.atan2(rest[i+2]-restCenter[2],rest[i]-restCenter[0]);
      const angle=old?Math.atan2(dz,dx):restAngle;angles.push(restAngle);distances.push(old);
      inside.push(old<outer(Math.cos(angle),Math.sin(angle)));
      if(!inside[c]){sin+=Math.sin(angle-restAngle);cos+=Math.cos(angle-restAngle)}
    }
    const rotation=Math.atan2(sin,cos);
    // A segment with clear endpoints may still enter the occupied convex
    // section. Treat its connected boundary as one contact, not two
    // unrelated one-sided vertex corrections.
    for(let c=0;c<width;c++){
      const next=(c+1)%width,a=at(r,c),b=at(r,next);
      let intersects=false;
      // Clip the material edge against the supporting polygon.
      let lo=0,hi=1;
      for(let j=0;j<hull.length;j++){
        const u=hull[j],w=hull[(j+1)%hull.length],ex=w[0]-u[0],ez=w[1]-u[1];
        const f0=ex*(p[a+2]-u[1])-ez*(p[a]-u[0]),f1=ex*(p[b+2]-u[1])-ez*(p[b]-u[0]);
        if(f0<0&&f1<0){lo=2;break}
        if(f0<0)lo=Math.max(lo,f0/(f0-f1));else if(f1<0)hi=Math.min(hi,f0/(f0-f1));
      }
      if(lo<hi)intersects=true;
      if(intersects){inside[c]=inside[next]=true}
    }
    for(let c=0;c<width;c++)if(inside[c]){
      const i=at(r,c),angle=angles[c]+rotation,dx=Math.cos(angle),dz=Math.sin(angle),d=outer(dx,dz);
      // Do not constrain the cloth to a body point: project material
      // along the selected nonpenetrating side only while contact occurs.
      const px=x+dx*Math.max(d,distances[c]),pz=z+dz*Math.max(d,distances[c]);
      p[i]=px;p[i+2]=pz;
      const normal=v[i]*dx+v[i+2]*dz;if(normal<0){v[i]-=normal*dx;v[i+2]-=normal*dz}
    }
  }
}

// The visible mesh is an interpolated copy. Keep the actual particles on
// their original pattern as well, or the next substep (including release)
// will simply reproduce a crossing. All distances here are in Silk units.
function retainCloth(sim,barrier){
  const {weave,contact15,skel}=sim;
  if(!weave||!contact15.live||!skel?.boneMatrices)return;
  const leg=vec(),axis=vec(),target=vec(),d=vec(),chest=new T.Matrix4(),changes=new WeakMap();
  const adjusted=new WeakMap();
  let previousContact=new WeakMap();

  // Scatter a particle correction with the same material weights as the
  // solver. Keep the existing fold, seam and thickness offsets on the mesh.
  function scatter(delta,panels,fitted=false){
    for(const panel of panels){
      const it=fitted?panel.mesh.it:panel.it;
      const xyz=it.freeWorld;
      if(!xyz||!it.o.visible)continue;
      const g=it.o.geometry,pos=g.attributes.position;
      const first=fitted?panel.begin:0,end=fitted?first+panel.count:pos.count;
      const ix=fitted?panel.s.ix:panel.ix??panel.id;
      const weights=fitted?panel.s.weights:panel.w??panel.weight;
      if(!ix||!weights)continue;
      const width=fitted?4:16;
      let dirty=false;
      for(let v=first;v<end;v++){
        if(panel.data?.[8*v+7]===2)continue; // separate sock solver
        let x=0,y=0,z=0;
        const a=panel.offset?panel.offset[v]:width*(fitted?panel.i+v-first:v);
        const b=panel.offset?panel.offset[v+1]:a+width;
        for(let k=a;k<b;k++){
          if(!weights[k])continue;
          const i=fitted?3*(panel.start+ix[k]):ix[k],w=fitted?weights[k]/255:weights[k];
          x+=w*delta[i];y+=w*delta[i+1];z+=w*delta[i+2];
        }
        if(!x&&!y&&!z)continue;
        const i=v*3;
        xyz[i]+=x;xyz[i+1]+=y;xyz[i+2]+=z;
        pos.setXYZ(v,unit*xyz[i],unit*xyz[i+1],unit*xyz[i+2]);
        dirty=true;
      }
      if(dirty){
        pos.needsUpdate=true;
        g.boundingBox=g.boundingSphere=null;
        g.computeVertexNormals();
      }
    }
  }

  return (contactFit=false,anchored=true,dt=0,reset=false,upperKey,lowerKey)=>{
    if(reset)previousContact=new WeakMap();
    // Velocity belongs to the native material. Dissipate its residual
    // energy between integrations, leaving the active grasp unconstrained.
    // Retain the qualified native decay for the unclassified wardrobe.
    // Catalog drag differences are in inverse seconds.
    const contactRate=8-PRESETS.wardrobe.response.drag;
    chest.fromArray(skel.boneMatrices,32); // chest bind-to-posed transform
    for(const [key,{p}] of contact15.live){
      const pants=key==='pants'?weave.pants?.current:null;
      const upper=key==='tops'?weave.upper:null;
      const coat=key==='outer'?weave.outer?.garments.find(g=>g.P===p):null;
      const fit=weave.stretch?.groups.find(c=>c.g?.p===p)?.g;
      const v=pants?.v??upper?.V??coat?.V??fit?.v;
      if(!v||p.length!==v.length)continue;
      if(!sim.fabric.wind&&!contact15.reaching&&!contact15.pointer&&
          !contact15.holds?.L&&!contact15.holds?.R){
        const fabric=pants?wardrobeMaterial(lowerKey,'bottom'):wardrobeMaterial(upperKey,'top');
        const drag=Math.exp(-dt*(contactRate+fabric.response.drag));
        for(let i=0;i<v.length;i++)v[i]*=drag;
      }
      let delta;
      const material=upper?.active?.openHemMaterial??coat?.openHemMaterial;
      const openHem=material&&material.length>1&&material.topology&&hemReachesPelvis(sim,p,material);
      const nativeStart=(contactFit||openHem)?p.slice():null;
      let prior=previousContact.get(p);
      const continuous=!!prior;
      if(!prior){prior=p.slice();previousContact.set(p,prior)}
      const pointer=contact15.pointer,reach=pointer?.hit?.id===key?pointer.viewerReach||0:0;
      const weights=reach?new Map(pointer.hit.patch.map(q=>[q.i/3,q.weight])):null;
      let allowance=adjusted.get(p);
      if(reach&&!allowance){allowance=new Float32Array(p.length);adjusted.set(p,allowance)}
      const extension=vec();
      for(let i=0;i<p.length;i+=3){
        const k=i/3;
        let radius;
        if(pants){
          // Follow the original leg through sparse poses. Blend from the
          // shin frame into the thigh and then the elastic at the pelvis.
          const F=pants.old,f=F[6],P=pants.P,y=P[i+1];
          const side=k<pants.nl?1:-1,j=side===1?0:3;
          const band=smooth(309,371,y);
          target.copy(f.o).addScaledVector(f.x,side*P[i])
            .addScaledVector(f.y,y-349-9*band).addScaledVector(f.z,P[i+2]);
          if(y<365){
            const foot=F[j],shin=F[j+1],thigh=F[j+2],t=smooth(120,225,y);
            if(y<177)leg.copy(foot.o).addScaledVector(shin.y,y-28);
            else leg.copy(shin.o).addScaledVector(thigh.y,y-177);
            leg.addScaledVector(axis.lerpVectors(shin.x,thigh.x,t).normalize(),side*(P[i]-30))
              .addScaledVector(axis.lerpVectors(shin.z,thigh.z,t).normalize(),P[i+2]);
            target.lerp(leg,1-smooth(255,365,y));
          }
          radius=37-22*band;
        }else if(upper||coat){
          if(coat&&coat.region[k]!==0&&!contactFit)continue; // sleeve contacts only
          const rest=coat?coat.S:upper.active.rest;
          target.fromArray(rest,i).multiplyScalar(unit).applyMatrix4(chest).divideScalar(unit);
          radius=27-9*smooth(454,502,rest[i+1]);
        }else{
          // The immutable sewn address tracks its own skin patch even
          // when the closest point would be on the far side of the limb.
          const b=fit.body[k],B=sim.fabric.B,U=fit.offset;
          for(let j=0;j<3;j++){
            const m=b+3+3*j;
            target.setComponent(j,B[b+j]+B[m]*U[i]+B[m+1]*U[i+1]+B[m+2]*U[i+2]);
          }
          radius=fit.seam[k]===1?13:fit.seam[k]?19:26;
        }
        d.fromArray(p,i).sub(target);
        // A local material grip can move along the full externally applied
        // displacement. Extend the support envelope only in that direction
        // rather than increasing an isotropic radius (which let the native
        // particles jump across the body). The surrounding sewn pattern
        // continues to support the rest of the garment.
        if(allowance){
          const weight=weights?.get(k)||0;
          if(weight&&pointer.viewerDisplacement)extension.copy(pointer.viewerDisplacement).multiplyScalar(weight);
          else extension.fromArray(allowance,i);
          const span=extension.lengthSq();
          if(span>1e-8){
            const t=T.MathUtils.clamp(d.dot(extension)/span,0,1);
            extension.multiplyScalar(t);
            d.sub(extension);
            // Remember only displacement attained by this material point.
            // Release does not snap the envelope back to its sewn address.
            extension.toArray(allowance,i);
          }
        }
        const length=d.length();
        const corrected=anchored&&length>radius&&!(coat&&coat.region[k]!==0);
        if(corrected)d.multiplyScalar(radius/length-1);
        else d.set(0,0,0);
        if(contactFit||continuous&&barrier.movingArms()){
          const contact=barrier.projectParticle(p,i,d,prior,continuous,!contactFit);
          if(contact){const vx=v[i],vy=v[i+1],vz=v[i+2],normalSpeed=vx*contact.x+vy*contact.y+vz*contact.z;
            if(normalSpeed<0){v[i]-=normalSpeed*contact.x;v[i+1]-=normalSpeed*contact.y;v[i+2]-=normalSpeed*contact.z}}
          for(let j=0;j<3;j++)prior[i+j]=p[i+j]+d.getComponent(j);
        }
        if(!d.lengthSq())continue;
        if(!delta){
          delta=changes.get(p);
          if(delta)delta.fill(0);
          else changes.set(p,delta=new Float32Array(p.length));
        }
        d.toArray(delta,i);
        for(let a=i;a<i+3;a++){
          p[a]+=delta[a];
          if(corrected)v[a]=0;
        }
      }
      if(openHem){
        const group=upper?.active??coat;
        if(settleOpenHem(sim,p,v,material,group)){
          if(!delta){delta=changes.get(p);if(!delta)changes.set(p,delta=new Float32Array(p.length));}
          for(let i=0;i<p.length;i++)delta[i]=p[i]-nativeStart[i];
        }
      }
      if(contactFit){
        // The independent contact projections can locally stretch adjoining
        // material nodes. Reconcile the actual authored edges with skin as
        // an inequality constraint, not a position target. If a proposed
        // correction crosses skin, permit the remaining tensile strain.
        const group=pants??upper?.active??coat??fit;
        const constraint=group?.fitContactEdges??(pants?{edges:pants.dist,stride:5,extension:null}:upper?.active?{edges:upper.active.edges,stride:5,extension:1.17}:coat?{edges:coat.E,stride:4,extension:1.29}:fit?{edges:fit.edges,stride:4,extension:fit.mat.stretch}:null);
        const prior=previousContact.get(p);
        if(constraint&&prior){
          barrier.reconcileParticles(p,constraint,prior);
          if(!delta){delta=changes.get(p);if(!delta)changes.set(p,delta=new Float32Array(p.length));}
          for(let i=0;i<p.length;i++)delta[i]=p[i]-nativeStart[i];
        }
      }
      prior.set(p);
      if(delta)scatter(delta,pants?.panels??upper?.active.meshes??coat?.pieces??fit.parts,!!fit);
    }
  };
}

// Reduce the relaxed circumference of the sewn cotton, leaving its
// original material coordinates intact for picking and pressure sensing.
function tensionKnit(pattern){
  const {constraint,edges,ribbonStart}=pattern;
  if(!constraint||!edges||constraint.length*5!==edges.length*6)return;
  const springs=pattern.constraint=constraint.slice();
  const lengths=pattern.edges=edges.slice();
  for(let i=0,j=0;i<springs.length;i+=6,j+=5){
    const span=Math.abs(springs[i]-springs[i+1])/3;
    // A row wraps at 32 nodes. Leave shoulder-to-neckline stitches alone.
    const ratio=i<ribbonStart?(span===1||span===31?.953:span%32===0?.979:.97)
      :span<=7?.985:1;
    springs[i+2]*=ratio;
    lengths[j+2]*=ratio;
  }
}

// The sewn meshes use rows for panels and cross sections for narrow
// bindings. Diffuse bends along a tape, never across its width. Keep its
// ends attached and let the final skin barrier resolve remaining contact.
function knitRows(item,ix){
  const rows=[];
  let start=0;
  for(const [name,,count] of item.labels??[]){
    const first=start;
    start+=count;
    const tape=/^(Strap|Shoulder tape|Bound edge|Folded binding)/.test(name);
    if(!tape&&!/^(Camisole|Ivory tank|Ruched cotton|Cotton singlet|Studio jersey|Halter front and lined sides|Bound neckline|Turned hem|Pullover body)$/.test(name))continue;
    // Read the row pitch from the first pattern triangle, before trimming.
    const i=ix.indexOf(first);
    if(i<0)continue;
    const j=i-i%3,width=Math.max(ix[j],ix[j+1],ix[j+2])-first;
    if(width<3||count%width||count/width<3||start>item.o.geometry.attributes.position.count)continue;
    rows.push({first:3*first,end:3*start,stride:3*width,tape});
  }
  return rows;
}

function relaxKnit(rows,p,temp,lift){
  for(const {first,end,stride,tape} of rows){
    // The wider stencil compensates for shrinkage at curved shoulders
    // and around the chest. Never average across a pattern boundary.
    const passes=tape?9:12;
    for(let pass=0;pass<passes;pass++){
      for(let i=first;i<end;i+=3){
        const col=(i-first)%stride;
        const along=i>=first+stride&&i<end-stride;
        const across=along&&!tape&&col>0&&col<stride-3;
        const u=across?.24:.30,v=.16;
        const wide=across&&col>=6&&col<stride-6;
        const crest=tape&&i>=first+2*stride&&i<end-2*stride;
        for(let k=i;k<i+3;k++)temp[k]=p[k]+
          (along?u*(p[k-stride]+p[k+stride]-2*p[k]):0)+
          (across?v*(p[k-3]+p[k+3]-2*p[k]):0)-
          (crest?.064*(p[k-2*stride]+p[k+2*stride]-2*p[k]):0)-
          (wide?.038*(p[k-6]+p[k+6]-2*p[k]):0);
      }
      p.set(temp.subarray(first,end),first);
      if(pass===1||pass===passes-4||pass===passes-1){
        for(let i=first+stride;i<end-stride;i+=3){
          const x=p[i],y=p[i+1],z=p[i+2];
          if(!lift(i)||pass===passes-1)continue;
          const dx=p[i]-x,dy=p[i+1]-y,dz=p[i+2]-z;
          // Leave room to smooth over a contact cell on the next pass.
          const extra=(tape?.001:.003)/Math.sqrt(dx*dx+dy*dy+dz*dz+1e-8);
          p[i]+=dx*extra;p[i+1]+=dy*extra;p[i+2]+=dz*extra;
        }
      }
    }
  }
}

// Implicit spring integration: correction is proportional to displacement
// from the user's contact point, with a stable time-step coefficient.
// No absolute travel cap and no inverse-distance saturation. Skin contact,
// sewn edges and fabric constraints remain in the normal solver.
export function viewerSpring(hit,p,point,dt){
  const strength=1-Math.exp(-195*Math.max(0,Math.min(dt,1/30)));
  for(const {i,offset,weight} of hit.patch){
    const x=point.x+offset.x-p[i],y=point.y+offset.y-p[i+1],z=point.z+offset.z-p[i+2];
    if(i===hit.k)hit.error=Math.hypot(x,y,z);
    const alpha=weight*strength;
    p[i]+=x*alpha;p[i+1]+=y*alpha;p[i+2]+=z*alpha;
  }
}

export function garmentControls(kit,sim){
  const resizeFit=createNativeFitSizer(sim,outfitIdentities,outfitSlots,upperPanel);
  const c=sim.contact15;
  if(!c||!kit.dragPlane)return null;
  if(typeof c.drag==='function'){
    const nativeDrag=c.drag;
    c.drag=function(hit,p,point,dt){
      if(this.pointer?.hit===hit)return viewerSpring(hit,p,point,dt);
      return nativeDrag.call(this,hit,p,point,dt);
    };
  }
  let grip=null,outfit='',changing=false,previous=0,settleUntil=0;
  let previousTension=null,tunedShorts=null;
  let measured=null,plan=null,regions=null,settling=0;
  const transit=new Map();
  let goals,feedback,stance;
  const barrier=garmentBarrier(sim);
  const retain=barrier&&retainCloth(sim,barrier);
  const structured=barrier&&installNativePairedLower(sim,barrier,supportOpenRows),fitted=barrier&&installNativeFittedLower(sim,barrier,supportOpenRows);
  const paired=structured||fitted?{
    prepare:o=>{structured?.prepare(o);fitted?.prepare(o);},
    step:dt=>{structured?.step(dt);fitted?.step(dt);},
    stepAsync:async dt=>{
      // Retain each installed adapter's own path. A synchronous adapter
      // has no async operation to await and must advance exactly once.
      for(const article of [structured,fitted])if(article){
        if(article.stepAsync)await article.stepAsync(dt);
        else article.step(dt);
      }
    },
    owns:it=>structured?.owns(it)||fitted?.owns(it),
    verified:it=>structured?.verified?.(it)||fitted?.verified(it),
    binding:(it,hit)=>structured?.owns(it)?structured.binding(it,hit):fitted?.binding(it,hit),
    get article(){return structured?.article?.active?structured.article:fitted?.article??structured?.article;},
    get report(){return structured?.article?.active?structured.report:fitted?.article?.active?fitted.report:fitted?.report??structured?.report;},
    get telemetry(){return structured?.article?.active?structured.telemetry:fitted?.telemetry??structured?.telemetry;}
  }:null;if(paired)sim.pairedLower=paired;
  const pattern=barrier&&sim.weave?.step&&patternWear(sim);
  let startingPattern=false,activePattern=false;
  if(pattern){
    const w=sim.weave,native=w.step;
    sim.wardrobeTextiles={pattern:null,report:null,get articles(){return activePattern?pattern.articles:[]},
      drawCapture(){
        if(!captureRigs.has(sim)||!activePattern)throw RangeError('Missing capture wardrobe');
        for(const a of pattern.articles)a.view.draw();
      }};
    w.step=function(body,...args){
      if(!activePattern)return native.call(this,body,...args);
      for(const a of pattern.articles)c.live.set(a.group.id,{p:a.group.p,seen:c.clock});
    };
  }
  let freshCloth=true;
  const fittedPants=new WeakSet(),knits=new WeakSet();
  const separate=state=>kit.wardrobe[state.outfit]?.length>1&&kit.wardrobe[state.target]?.length>1;
  function release(){
    if(grip)settleUntil=performance.now()+2200;
    grip=null;
    c.drop();
  }
  return {
    checkpoint(mesh){
      const saved=activePattern?pattern.captureDurable():null;
      if(activePattern&&!saved)throw RangeError('Missing accepted material checkpoint');
      return {...this.checkpointController(),textiles:saved&&{signature:saved.signature,pattern:saved}};
    },
    restoreCheckpoint(row,installMesh,shift){
      const saved=row.textiles?.format==='wardrobe-physical/1'?row.textiles:row.textiles?.pattern;
      if(!!saved!==activePattern)throw RangeError('Capture wardrobe selection changed');
      if(saved){
        if(!captureRigs.has(sim)&&!hostedRestoreRigs.has(sim))throw RangeError('Missing private capture rig');
        pattern.restoreCapture(saved);
        sim.wardrobeTextiles.report=pattern.report;
      }
      this.restoreController(row,shift);
    },
    checkpointController(){
      const itemIndex=it=>{
        const i=sim.list.indexOf(it);
        if(i<0)throw RangeError('Unknown native garment item');
        return i;
      };
      const seam=s=>s&&{...s,it:itemIndex(s.it)};
      return {outfit,changing,previous,settleUntil,previousTension,settling,startingPattern,freshCloth,goals,feedback,stance,
        grip:grip&&{...grip,attachment:grip.attachment&&{points:grip.attachment.points}},
        plan:plan&&{...plan,seam:seam(plan.seam)},
        measured:measured&&{offsets:measured.offsets,seams:[...measured.seams].map(([k,v])=>[k,seam(v)])},
        transit:[...transit].map(([it,v])=>[itemIndex(it),v]),
        barrier:barrier?.checkpoint()};
    },
    restoreController(row,shift){
      if(row.outfit!==outfit)throw RangeError('Garment selection changed');
      // The hidden native source's trimming cache must not replace the
      // welded indices on an already mounted private surface.
      if(!captureRigs.has(sim)||!activePattern)barrier?.restoreCheckpoint(row.barrier);
      ({changing,previous,settleUntil,previousTension,settling,startingPattern,freshCloth,goals,feedback,stance,grip,plan}=row);
      previous+=shift*1000;
      if(settleUntil)settleUntil+=shift*1000;
      regions=null;
      const seam=s=>s&&{...s,it:sim.list[s.it]};
      if(plan)plan.seam=seam(plan.seam);
      measured=row.measured&&{offsets:row.measured.offsets,
        seams:new Map(row.measured.seams.map(([k,v])=>[k,seam(v)]))};
      transit.clear();
      for(const [i,v] of row.transit)transit.set(sim.list[i],v);
    },
    openPanelContact:barrier?{project:barrier.projectParticle,resolve:barrier.openPanel,restore:barrier.restorePanel}:null,
    upperPanel,
    get textileSurfaces(){return activePattern?(matrix=>pattern.surfaces(matrix)):undefined;},
    get firstInterval(){return startingPattern?1/240:undefined;},
    layers(state,key){
      startingPattern=!!pattern&&!activePattern&&selected(state,key);
      if(state.motor?.layer)return kit.wardrobe[key];
      if(state.action==='change'&&state.progress>=.55&&state.progress<.72&&separate(state)){
        return wardrobeMixedLayers(kit.wardrobe,state.target,state.outfit);
      }
      return kit.wardrobe[key];
    },
    get held(){return !!(grip&&c.pointer&&!sim.wardrobeTextiles?.pattern?.report?.rejected)},
    fit(){
      if(feedback)return {motorReport:feedback};
      if(!measured||!measured.seams.size||changing||settling)return null;
      const result={offsets:measured.offsets,held:!!(grip&&c.pointer)};
      if(plan?.overlay){
        result.fitMotionId=plan.id;
        result.gripped=plan.gripped&&!plan.cancelled;
      }
      return result;
    },
    input(command,camera,occluders){
      if(!command||command.id==null)return false;
      const {id,x,y,phase}=command;
      if(grip&&grip.id!==id)return false;
      if(phase==='end'||phase==='cancel'){
        if(!grip)return false;
        release();
        return true;
      }
      if(!camera||!Number.isFinite(x)||!Number.isFinite(y)||changing)return false;
      camera.updateWorldMatrix(true,false);
      if(phase==='start'){
        if(grip||Math.abs(x)>1||Math.abs(y)>1)return false;
        grip=pick(kit,sim,outfit,command,camera,occluders);
        if(grip&&plan)plan.cancelled=true;
        return !!grip;
      }
      if(phase!=='move'||!grip||!c.pointer)return false;
      const ray=new T.Raycaster();
      ray.setFromCamera({x,y},camera);
      const inverse=sim.root.matrixWorld.clone().invert();
      const q=ray.ray.applyMatrix4(inverse).intersectPlane(grip.plane,vec());
      if(!q)return false;
      const delta=q.sub(grip.origin).divideScalar(unit);
      if(!Number.isFinite(delta.lengthSq()))return false;
      if(barrier&&grip.normal?.lengthSq()>.5){
        const inward=delta.dot(grip.normal);
        if(inward<0)delta.addScaledVector(grip.normal,-inward);
      }
      if(grip.attachment?.points){
        // Measure the available slide from the picked material to its
        // attachment using the current articulated arm, not a fixed length.
        const toSeam=vec().fromArray(grip.attachment.points,68).sub(grip.spot);
        const span=toSeam.length();
        if(span>1e-6){
          toSeam.divideScalar(span);
          const pull=delta.dot(toSeam);
          if(pull>span)delta.addScaledVector(toSeam,span-pull);
        }
      }
      c.pointer.cursor.copy(delta.add(grip.spot));
      // Contact removes only the component into the skin. Follow the skin
      // tangentially for the remaining pull instead of stopping at its first
      // touch. Recompute from the pick, so stationary input cannot drift.
      barrier?.slide(grip.spot,c.pointer.cursor);
      c.pointer.viewerDisplacement=c.pointer.cursor.clone().sub(grip.spot);
      c.pointer.viewerReach=c.pointer.viewerDisplacement.length();
      return true;
    },
    stepTime(elapsed,reset){
      const now=performance.now(),wall=(now-previous)*.001;
      previous=now;
      if(reset){freshCloth=true;barrier?.reset();release();transit.clear();measured=null;plan=null;settling=7;return this.firstInterval??1/30}
      if(startingPattern)return this.firstInterval;
      if(!elapsed&&(grip||now<settleUntil))elapsed=wall;
      // Long render gaps must not turn gravity into a single large impulse.
      return T.MathUtils.clamp(elapsed,1/240,1/30);
    },
    prepare(state,key,t){
      if(pattern){
        const next=selected(state,key);
        if(activePattern)pattern.restore();
        if(next!==activePattern){
          release();structured?.release();fitted?.release();barrier.restore();
          if(activePattern)pattern.release();
          c.live.clear();measured=regions=plan=null;settling=7;
          activePattern=next;sim.wardrobeTextiles.pattern=next?pattern:null;
          sim.wardrobeTextiles.report=null;
        }
      }
      barrier?.restore();
      // The loose shorts rely on the casing alone for support. Give it
      // firmer hoop tension without pinning the garment to the pelvis.
      if(outfitSlots(outfit).bottom!==outfitSlots(key).bottom&&Number.isFinite(sim.weave?.tension)){
        if(outfitSlots(key).bottom==='Short'){
          previousTension=sim.weave.tension;
          sim.weave.tension=1.75;
        }else if(previousTension!==null){
          sim.weave.tension=previousTension;
          previousTension=null;
        }
      }
      if(outfit!==key||state.action==='change'){
        freshCloth=true;
        measured=null;regions=null;plan=null;
        // The loose trouser hems can start 6 cm above the ankle before
        // gravity seats them. Count actual solves, independent of frame rate.
        settling=7;
      }
      outfit=key;
      changing=state.action==='change';
      if(!activePattern)paired?.prepare({changing,identity:outfitSlots(key).bottom,fit:fitDimensions(state.wardrobeFitScales||{},key,outfitIdentities(key)).bottom,anchored:state.wardrobeFitScales?.bodyAnchoring!==false,material:wardrobeMaterial(key,'bottom'),posture:state.posture});
      if(changing||grip&&!c.pointer)release();
      const motion=state.fitMotion;
      if(motion||state.action==='adjust'&&(state.fitDelta||state.target?.endsWith('_strap'))){
        const id=motion?.id??state.actionId,target=motion?.target??state.target;
        if(!plan||plan.id!==id||plan.target!==target){
          plan={id,target,cancelled:!!grip,overlay:!!motion,gripped:false};
        }
        // Never commandeer the hands during an object grip or a garment
        // change. A trouser cuff requires a planted, uninterrupted crouch.
        if(motion&&(changing||state.grip||state.posture==='lying'||
            target.endsWith('_trouser_cuff')&&state.action!=='wait'))plan.cancelled=true;
        plan.seam=measured?.seams.get(target);
      }else plan=null;
      feedback=null;
      if(state.motor?.layer){
        c.intent={L:null,R:null};
        c.reaching=true;
        goals=dressingPose(kit,sim,state.motor);
      }else gesture(kit,sim,state,t,plan);
    },
    finish(state,t,dt,readings,upperKey=outfit,lowerKey=upperKey,compute=false){
      // A reach alone does not establish contact. Retain the solver's
      // matching hand and garment hit so a slower sensor can see it after
      // release, even if the foreground has advanced to a new action.
      if(plan?.overlay&&plan.seam&&!plan.gripped&&!plan.cancelled){
        const group=plan.seam.it.sewn?.m.id??solverGroup(kit,plan.seam.it,0,outfit);
        plan.gripped=['L','R'].some(side=>c.intent[side]!=null&&c.holds?.[side]?.id===group);
      }
      const nativePattern=sim.weave?.pants?.current;
      if(nativePattern&&!fittedPants.has(nativePattern)){
        supportTrouserDrape(nativePattern);
        fittedPants.add(nativePattern);
      }
      // Silk assembles a garment lazily on its first solve. Fit the elastic
      // return and dry friction to this pair without changing the shared
      // fabric table, its current vertices or the user's grip.
      if(outfitSlots(outfit).bottom==='Short'){
        const shorts=sim.weave?.stretch?.groups?.find(c=>c.key==='Shorts')?.g;
        if(shorts?.mat&&shorts!==tunedShorts){
          shorts.mat={...shorts.mat,mu:.75,band:.895};
          tunedShorts=shorts;
        }
      }
      const top=sim.weave?.upper?.active;
      if(top&&!knits.has(top)){
        tensionKnit(top);
        knits.add(top);
      }
      if(!activePattern&&resizeFit(state,upperKey,lowerKey)){
        // The newly instantiated or changed material rest configuration must
        // be solved before rendering/capture. This is one native cloth
        // settling substep, not a visual mesh scale or persistent reset.
        sim.contact15.begin(sim,dt,false);sim.weave.step(sim,dt,false);sim.contact15.end();
        measured=null;regions=null;settling=7;
      }
      const topFit=fitDimensions(state.wardrobeFitScales||{},upperKey,outfitIdentities(upperKey)).top;
      const bottomFit=fitDimensions(state.wardrobeFitScales||{},lowerKey,outfitIdentities(lowerKey)).bottom;
      const anchored=state.wardrobeFitScales?.bodyAnchoring!==false;
      const upper=sim.weave?.upper,outer=sim.weave?.outer;
      const longHem=upper?.active?.openHemMaterial&&hemReachesPelvis(sim,upper.P,upper.active.openHemMaterial)||outer?.garments?.some(g=>g.awake&&g.openHemMaterial&&hemReachesPelvis(sim,g.P,g.openHemMaterial));
      const tensileContact=!anchored||topFit.some(v=>v<1)||bottomFit.some(v=>v<1)||longHem;
      if(activePattern&&(captureRigs.has(sim)||hostedRestoreRigs.has(sim))){
        pattern.mountCapture({top:topFit,bottom:bottomFit},state.execution?.cutOrigin);
        sim.wardrobeTextiles.report=pattern.report;
        return;
      }
      if(compute&&barrier&&!activePattern)return barrier.prepareAsync().then(complete);
      barrier?.prepare();
      return complete();
      function complete(){
        if(activePattern){
          sim.wardrobeTextiles.physicalAttention=wardrobeAttention(state,sim,{plan,readings,seams:measured?.seams,goals});
          if(compute)return pattern.stepAsync({top:topFit,bottom:bottomFit},dt,state.wardrobeCheckpoint?.pattern,sim.wardrobeTextiles.localPhysicalCandidate).catch(error=>{pattern.reject(error);measured=null;feedback=null;transit.clear();throw error;}).finally(()=>{sim.wardrobeTextiles.report=pattern.report;regions=null;}).then(afterContact);
          try{pattern.step({top:topFit,bottom:bottomFit},dt,state.wardrobeCheckpoint?.pattern);}
          catch(error){pattern.reject(error);measured=null;feedback=null;transit.clear();throw error;}
          finally{sim.wardrobeTextiles.report=pattern.report;regions=null;}
          afterContact();return;
        }
        retain?.(tensileContact,anchored,dt,freshCloth,upperKey,lowerKey);
        const pending=compute&&sim.nativeContactSolver?paired?.stepAsync(dt):paired?.step(dt);
        if(pending)return pending.then(afterContact);
        afterContact();
      }
      function afterContact(){
        freshCloth=false;
        const m=state.motor;
        let checkGrip;
        if(m?.layer)checkGrip=pullPattern(sim,m,goals,transit);
        else if(changing&&state.target!==state.outfit)
          transfer(kit,sim,transit,state,t,dt,separate(state));
        else transit.clear();
        if(!activePattern)barrier?.(transit,tensileContact,dt);
        if(checkGrip)feedback=checkGrip();
        if(m?.phase!=null){
          const feet=['FootL','FootR'].map(k=>sim.joints[k].getWorldPosition(vec()));
          const drift=[0,0];
          if(stance?.id===state.actionId&&state.clock>stance.time&&state.clock-stance.time<.45){
            const i=feet[0].y<feet[1].y?0:1,a=feet[i],b=stance.feet[i];
            if(a.y<.091&&b.y<.091){
              drift[0]=a.x-b.x;
              drift[1]=a.z-b.z;
            }
          }
          stance={id:state.actionId,time:state.clock,feet};
          const pose=motorBones.flatMap(k=>sim.joints[k].quaternion.toArray());
          pose.push(...sim.joints.Pelvis.position.toArray());
          feedback={serial:m.serial,bin:m.bin,phase:m.phase,drift,pose:pose.map(n=>+n.toFixed(6))};
          if(m.controls&&readings){
            feedback.controls=readings;
            // The separate head policy already applies this residual. Never
            // teach the base network to apply the same rotation a second time.
            if(m.controls.head_yaw!=null)feedback.pose.splice(16,4,...m.pose.slice(16,20).map(x=>x/Math.hypot(...m.pose.slice(16,20))));
          }
        }else stance=null;
        if(!changing&&kit.wardrobe[outfit]){
          regions??=seamMap(sim,outfit,kit.wardrobe[outfit]);
          measured=measure(sim,regions);
          if(settling)settling--;
        }
      }
    }
  };
}

// A movement command describes one waypoint. Never advance it locally:
// only a measurement of both pinches and the collision-corrected cloth
// can release the next waypoint in the resident's persistent controller.
function upperPanel(it){
  if(it.k==='Sport'||it.k==='Base')return it.labels.some(([name])=>name==='Studio jersey');
  return ['Top','Pullover','BerryTop','Tee','Ivory'].includes(it.k);
}

function dressingPose(kit,sim,m){
  const j=sim.joints,p=m.onePiece?Math.max(4,m.point-9):m.point,low=m.layer==='lower';
  const crouch=low?on(4,15,23,31,p):0;
  if(crouch)kit.poseReach(sim,1.2*crouch,'both','pants');
  const arm=smooth(0,4,m.point),closed=smooth(2,4,m.point)*(1-.65*smooth(4,7,m.retry%8));
  const goals=[];
  for(const [i,side] of ['L','R'].entries()){
    const sign=i?-1:1;
    // Step out of one opening at a time while the other foot supports us.
    const lift=low?on(14+4*i,16+4*i,18+4*i,20+4*i,p):0;
    if(lift){
      j['Thigh'+side].rotateX(-.54*lift);
      j['Shin'+side].rotateX(1.07*lift);
      j['Foot'+side].rotateX(-.53*lift);
    }
    const goal=m.reach?vec().fromArray(m.reach,3*i):low?vec(sign*.114,.91,.082)
      .lerp(vec(sign*.166,.435,.202),smooth(4,11,p))
      .lerp(vec(sign*.166,.096,.121),smooth(11,15,p))
      .lerp(vec(sign*.14,.078,.326),smooth(15+4*i,19+4*i,p))
      .lerp(vec(sign*.125,1.19,.4),smooth(23,31,p)):
      vec(sign*.078,1.054,.095)
      .lerp(vec(sign*.17,1.31,.18),smooth(4,10,p))
      .lerp(vec(sign*.15,1.675,.094),smooth(10,18,p))
      .lerp(vec(sign*.13,1.67,.308),smooth(18,23,p))
      .lerp(vec(sign*.125,1.19,.4),smooth(23,31,p));
    if(!m.reach&&m.onePiece)goal.lerp(vec(sign*.088,1.245,.106),1-smooth(4,13,m.point));
    goals.push(goal);
    const aim=goal.clone().add(vec().fromArray(m.bias,3*i));
    reach(j,side,aim,vec(sign,-.32,-.15),vec(-sign*.35,-1,.2),arm,closed);
    for(const finger of ['Index','Middle','Ring','Little'])
      j.digitEdits[finger+side].splice(0,3,32*closed,55*closed,28*closed);
    j.digitEdits['Thumb'+side].splice(0,2,32*closed,18*closed);
  }
  return goals;
}

function pullPattern(sim,m,goals,transit){
  const hands=['L','R'].map(k=>sim.contact15.hands[k].pinch.clone().multiplyScalar(unit));
  const low=m.layer==='lower',p=m.onePiece?Math.max(4,m.point-9):m.point;
  const load=smooth(4,low?10:9,p),gather=m.onePiece?smooth(4,13,m.point):0;
  const fold=smooth(low?19:18,25,p);
  const active=new Set();
  const errors=goals.flatMap((g,i)=>g.clone().sub(hands[i]).toArray());
  for(const item of sim.list){
    if(!item.cloth||!item.o.visible||!item.freeWorld||upperPanel(item)===low)continue;
    active.add(item);
    const g=item.o.geometry,attr=g.attributes.position,a=attr.array,src=item.source;
    let sheet=transit.get(item);
    if(!sheet){
      sheet={p:a.slice(),v:new Float32Array(a.length),goal:a.slice()};
      transit.set(item,sheet);
    }
    const {p:pos,v,goal}=sheet;
    const before=sheet.before??=pos.slice();
    before.set(pos);
    // Gather the free length toward the held seam. Keep front and back
    // on opposite sides of the head or legs until the opening is clear.
    for(let i=0;i<a.length;i+=3){
      const x=src[i],y=src[i+1],z=src[i+2],hand=hands[x>0?0:1];
      const side=x>0?1:-1;
      const spread=low?.65:1.36;
      const axle=low?.095:0;
      const gx=hand.x+(x-side*axle)*spread-side*(low?.028:.125);
      const gy=hand.y+(low?Math.min(.04,y-.93):y-1.25)*(low?.36:.25);
      const gz=hand.z+(z-.06)*(low?1.35:1.85);
      const hang=hand.y-Math.abs((low&&!m.onePiece?.94:1.34)-y)*.53;
      const lerp=T.MathUtils.lerp;
      goal[i]=lerp(a[i],lerp(gx,x*(low?.83:1.13),fold),load);
      goal[i+1]=lerp(a[i+1],Math.max(.014,lerp(gy,hang,fold)),load);
      goal[i+2]=lerp(a[i+2],lerp(gz,hand.z+z*.52,fold),load);
      if(m.onePiece&&y>.9){
        // Slide the back down the back, retaining the front/back separation
        // of the fitted pattern until both shoulder straps reach the hips.
        const gatherAtWaist=gather*(1-load)*smooth(.9,1.09,y);
        goal[i]+=gatherAtWaist*(x*1.35-a[i]);
        goal[i+1]+=gatherAtWaist*(.92+.1*(y-1.28)-a[i+1]);
        goal[i+2]+=gatherAtWaist*(z*1.5-a[i+2]);
      }
      if(!sheet.ready&&m.incoming){
        pos[i]=goal[i];pos[i+1]=goal[i+1];pos[i+2]=goal[i+2];
      }
      const dx=goal[i]-pos[i],dy=goal[i+1]-pos[i+1],dz=goal[i+2]-pos[i+2];
      const gain=Math.min(.74,.036/Math.max(1e-6,Math.hypot(dx,dy,dz)));
      for(let k=i;k<i+3;k++){
        v[k]=v[k]*.14+(goal[k]-pos[k])*gain;
        pos[k]+=v[k];
      }
    }
    sheet.ready=true;
    a.set(pos);
    attr.needsUpdate=true;
    g.boundingSphere=g.boundingBox=null;
    g.computeVertexNormals();
  }
  for(const it of transit.keys())if(!active.has(it))transit.delete(it);
  return ()=>{
    const nearest=[Infinity,Infinity],touch=[vec(),vec()];
    let sum=0,count=0;
    for(const sheet of transit.values()){
      // A pinned opening can settle against a knee without reaching its
      // unconstrained destination. At release require the fitted mesh itself.
      const {p}=sheet,goal=m.point<=4||p===31?sheet.goal:sheet.before;
      for(let i=0;i<p.length;i+=3){
        for(let j=0;j<2;j++){
          const q=hands[j],d=(q.x-p[i])**2+(q.y-p[i+1])**2+(q.z-p[i+2])**2;
          if(d<nearest[j]){
            nearest[j]=d;
            touch[j].fromArray(p,i).sub(q);
          }
        }
        sum+=(goal[i]-p[i])**2+(goal[i+1]-p[i+1])**2+(goal[i+2]-p[i+2])**2;
        count++;
      }
    }
    // Re-aim at the closest reachable fold after loss of contact.
    for(let j=0;j<2;j++)if(nearest[j]>.022**2){
      for(let k=0;k<3;k++)errors[j*3+k]=touch[j].getComponent(k);
    }
    return {serial:m.serial,hands:goals.flatMap((g,i)=>g.clone().add(vec().fromArray(m.bias,i*3)).toArray()),error:errors,gap:Math.sqrt(Math.max(...nearest)),residual:Math.sqrt(sum/count)};
  };
}

// Compatibility with pre-motor recordings. Live Silk changes use pullPattern.
function transfer(kit,sim,transit,state,t,dt,separate){
  const before=kit.wardrobe[state.outfit],after=kit.wardrobe[state.target];
  if(!before||!after)return;
  const hip=sim.joints.Pelvis.getWorldPosition(vec());
  const hands=sim.contact15.hands;
  for(const item of sim.list){
    const {o,k,freeWorld:xyz,source}=item;
    if(!item.cloth||!o.visible||!xyz||!source)continue;
    if(before.includes(k)&&after.includes(k))continue;
    const leaving=before.includes(k);
    const bottom=separate&&(leaving?before:after)[0]!==k;
    const mid=bottom?.72:.55;
    const carry=leaving?smooth(bottom?.56:.33,mid,t):1-smooth(mid,bottom?.93:.79,t);
    const palm=hands[leaving?'R':'L']?.pinch;
    if(!palm||!carry){transit.delete(item);continue}
    const grip=palm.clone().multiplyScalar(unit);
    const g=o.geometry,vertices=g.attributes.position;
    let sheet=transit.get(item);
    if(!sheet){
      const held=vertices.array.slice();
      sheet={p:held,v:new Float32Array(held.length)};
      transit.set(item,sheet);
    }
    const {p,v}=sheet,initial=!leaving&&!sheet.started;
    sheet.started=true;
    // Progressively transfer support from the body to the fingertips.
    // Hold the leading seam higher than the hem. The unheld edge hangs
    // under its own weight and follows changes in hand velocity.
    const ceiling=bottom?.939:1.302;
    const steps=Math.ceil(dt*120),h=dt/steps;
    const travel=4*carry*(1-carry);
    for(let i=0;i<p.length;i+=3){
      const depth=Math.max(0,ceiling-source[i+1]);
      const bias=bottom?Math.min(.88,depth):Math.min(.35,depth);
      const stiffness=1900/(1+3*bias);
      const damp=Math.exp(-1.55*Math.sqrt(stiffness)*h);
      const fold=grip.x+source[i]*.56;
      const hanging=grip.y-depth*(bottom?.83:.74);
      const front=Math.max(hip.z+.155,grip.z)+source[i+2]*.45;
      const x=T.MathUtils.lerp(unit*xyz[i],fold,carry);
      const y=T.MathUtils.lerp(unit*xyz[i+1],hanging,carry)+.059*travel;
      const z=T.MathUtils.lerp(unit*xyz[i+2],front,carry)+.09*travel;
      if(initial){p[i]=x;p[i+1]=y;p[i+2]=z}
      for(let j=0;j<steps;j++){
        v[i]=(v[i]+(x-p[i])*stiffness*h)*damp;
        v[i+1]=(v[i+1]+((y-p[i+1])*stiffness-9.81*carry)*h)*damp;
        v[i+2]=(v[i+2]+(z-p[i+2])*stiffness*h)*damp;
        p[i]+=v[i]*h;
        p[i+1]=Math.max(.012,p[i+1]+v[i+1]*h);
        p[i+2]+=v[i+2]*h;
      }
    }
    // Limit tensile strain on real pattern edges while permitting the
    // material to gather and fold under compression.
    const f=g.index.array;
    for(let i=0;i<f.length;i++){
      const a=f[i]*3,b=f[i%3===2?i-2:i+1]*3;
      const x=p[b]-p[a],y=p[b+1]-p[a+1],z=p[b+2]-p[a+2];
      const d=x*x+y*y+z*z;
      const dx=xyz[b]-xyz[a],dy=xyz[b+1]-xyz[a+1],dz=xyz[b+2]-xyz[a+2];
      const max=unit*unit*1.28*(dx*dx+dy*dy+dz*dz);
      if(d<=max||d<1e-10)continue;
      const w=.5*(1-Math.sqrt(max/d));
      p[a]+=w*x;p[a+1]+=w*y;p[a+2]+=w*z;
      p[b]-=w*x;p[b+1]-=w*y;p[b+2]-=w*z;
    }
    const free=smooth(0,.21,carry);
    for(let i=0;i<p.length;i++)vertices.array[i]=T.MathUtils.lerp(unit*xyz[i],p[i],free);
    vertices.needsUpdate=true;
    g.computeVertexNormals();
    g.boundingSphere=g.boundingBox=null;
  }
}

// Clearance in the posed rig, in metres. Free panels and the skin cache
// already use this frame before the room transform is restored.
export function garmentBarrier(sim){
  const skin=sim.fabric;
  if(!skin?.base?.length||!skin.B)return null;
  let frame=0;
  const pieces=[],cache=new WeakMap(),point=vec(),q=vec(),r=vec();
  let count=0;
  function include(it,n,packed){
    const ix=it.o.geometry.index?.array;
    pieces.push({it,n,packed,ix,start:count*3});
    count+=n;
  }
  for(const [it,n] of skin.base)include(it,n,true);
  for(const it of sim.list){
    if((it.k==='Surface'||it.k==='Arms')&&it.o.isSkinnedMesh&&!pieces.some(b=>b.it===it))
      include(it,it.o.geometry.attributes.position.count,false);
  }
  const xyz=new Float32Array(count*3),previous=new Float32Array(count*3);
  // Measure arm motion in the same local frame as the occupancy field.
  // Each short section of a bending arm translates independently. Bounds
  // are only a broad phase: contact still requires entering posed skin.
  const arms=[];
  for(const {it,start,n} of pieces)if(it.k==='Arms'){
    const span=n===4275?45*6:n;
    for(let i=0;i<n;i+=span)
      arms.push({start:start+3*i,end:start+3*Math.min(i+span,n)});
  }
  let moving=false;
  function armMotion(){
    for(const a of arms){
      let x=Infinity,y=Infinity,z=Infinity,X=-Infinity,Y=-Infinity,Z=-Infinity;
      let dx=0,dy=0,dz=0,cx=0,cy=0,cz=0;
      for(let k=a.start;k<a.end;k+=3){
        x=Math.min(x,previous[k],xyz[k]);X=Math.max(X,previous[k],xyz[k]);
        y=Math.min(y,previous[k+1],xyz[k+1]);Y=Math.max(Y,previous[k+1],xyz[k+1]);
        z=Math.min(z,previous[k+2],xyz[k+2]);Z=Math.max(Z,previous[k+2],xyz[k+2]);
        cx+=previous[k];cy+=previous[k+1];cz+=previous[k+2];
        dx+=xyz[k]-previous[k];dy+=xyz[k+1]-previous[k+1];dz+=xyz[k+2]-previous[k+2];
      }
      const f=3/(a.end-a.start);
      a.dx=dx*f;a.dy=dy*f;a.dz=dz*f;
      a.active=a.dx*a.dx+a.dy*a.dy+a.dz*a.dz>1e-8;
      if(!a.active)continue;
      moving=true;
      a.cx=cx*f;a.cy=cy*f;a.cz=cz*f;
      a.r2=0;
      for(let k=a.start;k<a.end;k+=3){
        const u=previous[k]-a.cx,v=previous[k+1]-a.cy,w=previous[k+2]-a.cz;
        a.r2=Math.max(a.r2,u*u+v*v+w*w);
      }
      a.r2=(Math.sqrt(a.r2)+.009)**2;
      a.x=x-.009;a.y=y-.009;a.z=z-.009;
      a.X=X+.009;a.Y=Y+.009;a.Z=Z+.009;
    }
  }
  // Translate the start of the relative trajectory into this frame.
  // Use the closest overlapping section so a point near the elbow is
  // advanced once, even when several swept bounds overlap.
  const relativeStart=(from,to)=>relativeOccupancyStart(arms,moving,from,to);
  const raster=contactRasterizer();
  // Ordered skin topology is fixed on the enrolled rig. Repack changed
  // indices explicitly so editor mutations cannot reuse an obsolete grid.
  let triangles,valid=false,lo=new Int32Array(),hi=new Int32Array();
  function topology(){
    let length=0;
    for(const p of pieces){p.ix=p.it.o.geometry.index?.array;length+=p.ix?.length??0}
    let fresh=!triangles||triangles.length!==length;
    if(fresh)triangles=new Uint32Array(length);
    let k=0;
    for(const {ix,start} of pieces)if(ix){
      const offset=start/3;
      for(let i=0;i<ix.length;i++,k++){
        const v=ix[i]+offset;
        if(v!==triangles[k]){
          if(!fresh){triangles=triangles.slice();fresh=true}
          triangles[k]=v;
        }
      }
    }
    if(fresh)valid=false;
  }
  let field=new Uint8Array(),queue=new Int32Array(),nx,ny,nz,slab,ox,oy,oz,scale,occupancyRevision={};
  function build(compute=false){
    const wasMoving=moving;topology();
    moving=false;
    let x=Infinity,y=Infinity,z=Infinity,X=-Infinity,Y=-Infinity,Z=-Infinity;
    for(const {it,n,packed,start} of pieces){
      for(let i=0;i<n;i++){
        const p=start+i*3;
        if(packed){
          xyz[p]=skin.B[p*4]*unit;
          xyz[p+1]=skin.B[p*4+1]*unit;
          xyz[p+2]=skin.B[p*4+2]*unit;
        }else it.o.getVertexPosition(i,point).applyMatrix4(it.o.matrixWorld).toArray(xyz,p);
        x=Math.min(x,xyz[p]);X=Math.max(X,xyz[p]);
        y=Math.min(y,xyz[p+1]);Y=Math.max(Y,xyz[p+1]);
        z=Math.min(z,xyz[p+2]);Z=Math.max(Z,xyz[p+2]);
      }
    }
    // Keep the grid in rig coordinates and integral cell offsets so an
    // unrelated moving extremity does not shift all surface samples.
    if(!Number.isFinite(x+y+z+X+Y+Z)||Math.max(X-x,Y-y,Z-z)>6)
      throw new Error('Invalid posed skin bounds');
    // Exact equality of all pose samples, including skinned patches. An
    // unchanged body still receives full cloth, hand and sensing updates.
    if(valid){
      let i=0;
      while(i<xyz.length&&xyz[i]===previous[i])i++;
      if(i===xyz.length){if(wasMoving)occupancyRevision={};cachedContact();return}
    }
    if(valid)armMotion();
    occupancyRevision={};valid=false;
    previous.set(xyz);
    scale=1/.006;
    do{
      ox=4-Math.floor(x*scale);oy=4-Math.floor(y*scale);oz=4-Math.floor(z*scale);
      nx=ox+5+Math.ceil(X*scale);ny=oy+5+Math.ceil(Y*scale);nz=oz+5+Math.ceil(Z*scale);
      slab=nx*ny;
      if(slab*nz<14000000)break;
      scale*=.9;
    }while(scale>1);
    const size=slab*nz;
    if(field.length<size)field=new Uint8Array(Math.ceil(size*1.25));
    field.fill(0,0,size);
    const rows=ny*nz;
    if(lo.length<rows){lo=new Int32Array(rows);hi=new Int32Array(rows)}
    lo.fill(nx,0,rows);hi.fill(-1,0,rows);
    function mark(x,y,z){
      const i=(x+.5)|0,j=((y+.5)|0)+ny*((z+.5)|0);
      field[i+nx*j]=255;
      if(i<lo[j])lo[j]=i;
      if(i>hi[j])hi[j]=i;
    }
    for(let i=0;i<xyz.length;i+=3){
      xyz[i]=xyz[i]*scale+ox;
      xyz[i+1]=xyz[i+1]*scale+oy;
      xyz[i+2]=xyz[i+2]*scale+oz;
      mark(xyz[i],xyz[i+1],xyz[i+2]);
    }
    function markVoxel(index){
      const j=Math.floor(index/nx),i=index-j*nx;
      field[index]=255;
      if(i<lo[j])lo[j]=i;
      if(i>hi[j])hi[j]=i;
    }
    // The CPU can close the authored open rings while WebGPU rasterizes
    // the independent triangles. Flood only after both paths have joined.
    const submitted=compute?raster(xyz,triangles,nx,ny,nz,mark,markVoxel):null;
    if(!submitted)rasterCPU(xyz,triangles,mark);
    // The skin is split into open patches at the shoulders and hips, and
    // has a thin return layer inside each lower leg. Fill its cross sections
    // before flooding to avoid mistaking the hollow interior for free air.
    function rings(start,n,width){
      for(let i=start;i+width*3<=start+n*3;i+=width*3){
        let x=0,y=0,z=0;
        for(let j=i;j<i+width*3;j+=3){x+=xyz[j];y+=xyz[j+1];z+=xyz[j+2]}
        x/=width;y/=width;z/=width;
        for(let j=i;j<i+width*3;j+=3){
          const u=xyz[j]-x,v=xyz[j+1]-y,w=xyz[j+2]-z;
          const steps=Math.ceil(Math.max(Math.abs(u),Math.abs(v),Math.abs(w)));
          for(let k=0;k<steps;k++)mark(x+u*k/steps,y+v*k/steps,z+w*k/steps);
        }
      }
    }
    for(const {it,start,n} of pieces){
      if(it.k==='Arms'&&n===4275)rings(start,n,45);
      if(it.k==='Surface'&&n===17680)rings(start,n,85);
      if(it.k==='Foundation'&&n===10009){
        rings(start,5525,85);
        for(const j of [5525,7767])rings(start+j*3,2160,80);
      }
      if(/^Covered/.test(it.k)&&n===1600)rings(start,n,80);
      if(/^Skin/.test(it.k)&&n===19680)rings(start,n/2,80);
    }
    if(submitted)return submitted.then(()=>fill(rows));
    fill(rows);
  }
  function fill(rows){
    // Only the spans between skin samples can enclose the body. Flood the
    // open space between the limbs, then propagate depth from the exterior.
    let capacity=0;
    for(let j=0;j<rows;j++)if(hi[j]>=0){
      const a=j*nx+lo[j],b=j*nx+hi[j];
      capacity+=b-a+1;
      for(let i=a;i<=b;i++)if(!field[i])field[i]=254;
    }
    if(queue.length<capacity)queue=new Int32Array(Math.ceil(capacity*1.3));
    let tail=0;
    function flood(i){
      if(field[i]===254){queue[tail++]=i;field[i]=0}
    }
    function boundary(i){
      return !(field[i-1]&&field[i+1]&&field[i-nx]&&field[i+nx]&&field[i-slab]&&field[i+slab]);
    }
    for(let j=0;j<rows;j++)if(hi[j]>=0){
      for(let i=j*nx+lo[j],b=j*nx+hi[j];i<=b;i++)if(field[i]===254&&boundary(i))flood(i);
    }
    for(let k=0;k<tail;k++){
      const i=queue[k];
      flood(i-1);flood(i+1);flood(i-nx);flood(i+nx);flood(i-slab);flood(i+slab);
    }
    tail=0;
    for(let j=0;j<rows;j++)if(hi[j]>=0){
      for(let i=j*nx+lo[j],b=j*nx+hi[j];i<=b;i++)if(field[i]&&boundary(i)){
        queue[tail++]=i;field[i]=1;
      }
    }
    function visit(i,d){
      if(field[i]>=254){queue[tail++]=i;field[i]=d}
    }
    for(let k=0;k<tail;k++){
      const i=queue[k],d=field[i]+1;
      visit(i-1,d);visit(i+1,d);visit(i-nx,d);visit(i+nx,d);visit(i-slab,d);visit(i+slab,d);
    }
    valid=true;
  }
  const sample=(x,y,z)=>sampleOccupancy(field,nx,ny,nz,slab,x,y,z);
  function resolve(item,transit,contactFit=false,dt=0){
    const g=item.o.geometry,ix=g.index.array,pos=g.attributes.position,ar=pos.array;
    let work=cache.get(item);
    if(!work){
      work={original:g.index,offset:new Float32Array(ar.length),moved:new Uint16Array(pos.count),
        depth:new Float32Array(pos.count),before:new Float32Array(ar.length),
        rawPrior:new Float32Array(ar.length)};
      cache.set(item,work);
    }
    // Keep the full pattern for contact binding and fixed-topology
    // recording. An index in the exterior mesh can refer to another
    // pattern triangle after opposing inner panels have been separated.
    g.userData.garmentPattern=ix;
    const {offset,depth,moved,before,rawPrior}=work;
    // A carried sheet and the newly seated pattern occupy different
    // frames. Sweep while carrying, but never drag the seated back panel
    // from the palm through the torso when switching back to the solver.
    const carrying=!!transit?.has(item);
    const seated=work.carrying&&!carrying;
    work.carrying=carrying;
    if(carrying||seated)work.sweepUntil=0;
    else if(sim.contact15?.reaching||sim.contact15?.pointer||sim.contact15?.holds?.L||sim.contact15?.holds?.R)
      work.sweepUntil=frame+4;
    const continuous=!seated&&work.frame===frame-1;
    const swept=continuous&&(carrying||contactFit||frame<=work.sweepUntil);
    work.frame=frame;
    const prior=work.prior??=new Float32Array(ar.length);
    before.set(ar);
    if(item.source&&item.freeWorld){
      if(!item.garmentSupport||item.garmentSupport.length!==ar.length)item.garmentSupport=new Float32Array(ar.length);
      for(let i=0;i<ar.length;i++)item.garmentSupport[i]=ar[i]/unit;
    }
    moved.fill(0);
    const seam=item.map?.seams;
    // Periodic render charts duplicate one physical material vertex.
    // Apply contact to the coincident pair throughout the solve, rather
    // than welding two independently projected exits after validation.
    const partner=item.contactPartners;
    function weld(i){
      const other=partner?.[i/3];
      if(other==null||other<0)return;
      const j=other*3;ar[j]=ar[i];ar[j+1]=ar[i+1];ar[j+2]=ar[i+2];
      moved[other]=Math.max(moved[other],moved[i/3]);
    }
    let touched=false;
    function gap(i){
      return sample(ar[i]*scale+ox,ar[i+1]*scale+oy,ar[i+2]*scale+oz);
    }
    function lift(i,h=.92){
      const x=ar[i]*scale+ox,y=ar[i+1]*scale+oy,z=ar[i+2]*scale+oz;
      const d=sample(x,y,z);
      if(d<=.20){weld(i);return false;}
      h=d>1?Math.min(d,3):h;
      const u=sample(x-h,y,z)-sample(x+h,y,z);
      const v=sample(x,y-h,z)-sample(x,y+h,z);
      const w=sample(x,y,z-h)-sample(x,y,z+h);
      const l=Math.sqrt(u*u+v*v+w*w);
      if(l<1e-4){weld(i);return false;}
      const step=Math.min(2,(d-.12)*1.05)/(scale*l);
      ar[i]+=u*step;ar[i+1]+=v*step;ar[i+2]+=w*step;weld(i);
      return true;
    }
    // Some authored garment tubes contain return geometry near opposite
    // skin surfaces. Re-projecting an almost stationary buried point from
    // scratch flips its correction between opposing exits. Track the
    // previous exterior contact side under small real native movements;
    // keep every original panel and let the usual collision oracle trim
    // only triangles that actually remain inside the skin.
    for(let i=0;i<ar.length;i+=3){
      const k=i/3,buried=gap(i)/scale;
      const motion=continuous?Math.hypot(ar[i]-rawPrior[i],ar[i+1]-rawPrior[i+1],ar[i+2]-rawPrior[i+2]):0;
      // On shallow contact, retain the last exterior side when the native
      // material barely moved. Apply the real displacement and lift against
      // this frame's posed surface; never freeze a deliberate pull.
      if(continuous&&!carrying&&!sim.contact15?.pointer&&!sim.contact15?.holds?.L&&!sim.contact15?.holds?.R&&motion<.004&&buried>0.001){
        const x=prior[i]+ar[i]-rawPrior[i],y=prior[i+1]+ar[i+1]-rawPrior[i+1],z=prior[i+2]+ar[i+2]-rawPrior[i+2];
        const cachedDepth=sample(x*scale+ox,y*scale+oy,z*scale+oz);
        if((cachedDepth<2.5||cachedDepth<buried*scale*.65)&&Math.hypot(x-ar[i],y-ar[i+1],z-ar[i+2])>.008){
          ar[i]=x;ar[i+1]=y;ar[i+2]=z;touched=true;moved[k]=1;weld(i);
        }
      }
    }
    // Measure whether the panel as a whole is settling. A few buried
    // return vertices can alternate between opposite skin exits even as
    // the material slows. They must not wake the entire garment.
    let settle=0;
    if(dt>0&&continuous&&!carrying&&!skin.wind&&!sim.contact15?.reaching&&
        !sim.contact15?.pointer&&!sim.contact15?.holds?.L&&!sim.contact15?.holds?.R){
      let energy=0;
      for(let i=0;i<ar.length;i+=3){
        const x=before[i]-rawPrior[i],y=before[i+1]-rawPrior[i+1],z=before[i+2]-rawPrior[i+2];
        energy+=Math.min(.0001,x*x+y*y+z*z);
      }
      settle=1-smooth(.000016,.000049,energy/pos.count);
    }
    rawPrior.set(before);
    // A fast pull can start and finish in air on opposite sides of a
    // limb. Stop at first entry. Rebuilds and newly equipped panels have
    // no valid history. Reproject a moving body's engulfed start below.
    const start=vec(),end=vec();
    if(continuous&&(swept||moving))for(let i=0;i<ar.length;i+=3){
      start.fromArray(prior,i);end.fromArray(ar,i);
      const relative=relativeStart(start,end);
      if(!swept&&!relative)continue;
      const u=ar[i]-start.x,v=ar[i+1]-start.y,w=ar[i+2]-start.z;
      const steps=Math.min(1024,Math.ceil(scale*2*Math.max(Math.abs(u),Math.abs(v),Math.abs(w))));
      if(steps<2)continue;
      const x=start.x*scale+ox,y=start.y*scale+oy,z=start.z*scale+oz;
      // A previous exterior point can fall just inside the next grid
      // cell after translating a section. Resolve that small overlap on
      // the incoming side, before the free endpoint can change sides.
      const atStart=sample(x,y,z);
      if(atStart>.32){
        if(relative&&atStart<1.5){
          start.toArray(ar,i);
          touched=true;moved[i/3]=1;weld(i);
        }
        continue;
      }
      for(let j=1;j<=steps;j++){
        const h=scale*j/steps;
        if(sample(x+h*u,y+h*v,z+h*w)<=.42)continue;
        const t=(j-1)/steps;
        ar[i]=start.x+t*u;ar[i+1]=start.y+t*v;ar[i+2]=start.z+t*w;
        touched=true;
        moved[i/3]=1;weld(i);
        break;
      }
    }
    for(let i=0;i<pos.count;i++){
      if(gap(i*3)<.20)continue;
      touched=true;
      moved[i]=1;
      for(let j=0;j<16;j++)if(!lift(i*3))break;
    }

    // Relax the displacement along the pattern rather than smoothing
    // the garment itself. Preserve the existing folds and fitted shape.
    for(let pass=0;pass<4&&touched;pass++){
      offset.fill(0);depth.fill(0);
      for(let j=0;j<ix.length;j+=3){
        const a=ix[j],b=ix[j+1],c=ix[j+2];
        if(!moved[a]&&!moved[b]&&!moved[c])continue;
        for(let h=0;h<3;h++){
          const u=ix[j+h],v=ix[j+(h+1)%3],i=3*u,k=3*v;
          const x=(ar[k]-before[k])-(ar[i]-before[i]),y=(ar[k+1]-before[k+1])-(ar[i+1]-before[i+1]),z=(ar[k+2]-before[k+2])-(ar[i+2]-before[i+2]);
          // The largest correction jump is not a reason to disconnect a material edge.
          offset[i]+=x;offset[i+1]+=y;offset[i+2]+=z;depth[u]++;
          offset[k]-=x;offset[k+1]-=y;offset[k+2]-=z;depth[v]++;
        }
      }
      for(let i=0;i<pos.count;i++)if(depth[i]){
        const k=i*3;
        const t=.73/depth[i];
        ar[k]+=offset[k]*t;ar[k+1]+=offset[k+1]*t;ar[k+2]+=offset[k+2]*t;
        if(Math.abs(ar[k]-before[k])+Math.abs(ar[k+1]-before[k+1])+Math.abs(ar[k+2]-before[k+2])>.0002)moved[i]=1;
        for(let j=0;j<4;j++)if(!lift(k))break;
      }
    }
    if(!carrying){
      const rows=work.knit??=knitRows(item,ix);
      if(rows.length){
        relaxKnit(rows,ar,offset,lift);
        touched=true;
      }
    }
    // Contact projection and knit relaxation can amplify sub-millimetre
    // changes into a new fold every frame. Dissipate these small changes
    // in the material surface, before the final contact and triangle tests.
    // Full response for manipulation, wind and bulk motion. A moving arm
    // is an external force even when the underlying panel was at rest.
    if(settle){
      const decay=settle*Math.exp(-dt*6);
      for(let i=0;i<ar.length;i+=3){
        const x=prior[i]-ar[i],y=prior[i+1]-ar[i+1],z=prior[i+2]-ar[i+2];
        const d=x*x+y*y+z*z;
        if(d===0)continue;
        if(moving&&d>.000025&&relativeStart(start.fromArray(prior,i),end.fromArray(ar,i)))continue;
        const f=decay;
        ar[i]+=f*x;ar[i+1]+=f*y;ar[i+2]+=f*z;
        for(let j=0;j<4;j++)if(!lift(i))break;
        moved[i/3]=1;touched=true;
      }
    }
    // Check the interior of each panel too. A long edge spanning a crease
    // can go straight through it even when its endpoints are both clear.
    const probe=vec();
    function contact(a,b,c){
      const x=ar[a]*scale+ox,y=ar[a+1]*scale+oy,z=ar[a+2]*scale+oz;
      const u=(ar[b]-ar[a])*scale,v=(ar[b+1]-ar[a+1])*scale,w=(ar[b+2]-ar[a+2])*scale;
      const l=(ar[c]-ar[a])*scale,m=(ar[c+1]-ar[a+1])*scale,n=(ar[c+2]-ar[a+2])*scale;
      const steps=Math.ceil(Math.max(Math.abs(u),Math.abs(v),Math.abs(w),Math.abs(l),Math.abs(m),Math.abs(n),Math.abs(u-l),Math.abs(v-m),Math.abs(w-n))*1.5);
      if(steps<=1)return false;
      if(steps>64){probe.set(0,0,0);return true}
      for(let j=0;j<steps;j++){
        const f=j/steps;
        for(let k=j?0:1;k<=steps-j;k++){
          const g=k/steps;
          const X=x+u*f+l*g,Y=y+v*f+m*g,Z=z+w*f+n*g;
          const d=sample(X,Y,Z);
          if(d>.40){
            const h=1;
            probe.set(sample(X-h,Y,Z)-sample(X+h,Y,Z),
              sample(X,Y-h,Z)-sample(X,Y+h,Z),
              sample(X,Y,Z-h)-sample(X,Y,Z+h)).normalize();
            probe.multiplyScalar(Math.min(1.2,d)/scale);
            return true;
          }
        }
      }
      return false;
    }
    function stretched(i,j){
      const dx=ar[i]-ar[j],dy=ar[i+1]-ar[j+1],dz=ar[i+2]-ar[j+2];
      const d=dx*dx+dy*dy+dz*dz;
      if(d<.0004)return false;
      const x=before[i]-before[j],y=before[i+1]-before[j+1],z=before[i+2]-before[j+2];
      return d>.0001+4*(x*x+y*y+z*z);
    }
    // Only vertices corrected in the sweeps below can invalidate a clear
    // triangle. The final trim can reuse every other exact probe result.
    const changed=work.changed??=new Uint32Array(pos.count);
    const clear=work.clear??=new Uint32Array(ix.length/3);
    let edit=1;
    changed.fill(edit);clear.fill(0);
    // Push a contacting patch together so that a free corner cannot
    // drag the centre of a stretched triangular panel through the skin.
    for(let pass=0;pass<3;pass++){
      let corrections=0;
      for(let j=0;j<ix.length;j+=3){
        const a=ix[j],b=ix[j+1],c=ix[j+2];
        if(pass&&moved[a]!==pass+1&&moved[b]!==pass+1&&moved[c]!==pass+1)continue;
        if(!contactFit&&(stretched(a*3,b*3)||stretched(b*3,c*3)||stretched(c*3,a*3)))continue;
        if(!contact(a*3,b*3,c*3)){
          clear[j/3]=edit;
          continue;
        }
        edit++;
        for(let h=0;h<3;h++){
          const v=ix[j+h],i=3*v;
          changed[v]=edit;
          if(partner?.[v]>=0)changed[partner[v]]=edit;
          moved[v]=pass+2;
          ar[i]+=probe.x;ar[i+1]+=probe.y;ar[i+2]+=probe.z;
          lift(i);
        }
        corrections++;
      }
      if(corrections)touched=true;
      else break;
    }
    prior.set(ar);
    if(!touched)return;
    // Some source patterns continue two leg tubes through the entire
    // pelvis. Their interior walls span opposite exits of the volume and
    // cannot be part of a fitted shell. Rebuild only the exterior indices
    // from the full pattern, leaving the actual body and liner intact.
    let count=0,omit=0;
    const remap=work.remap??=new Int32Array(ix.length/3);
    const trim=work.trim??=new ix.constructor(ix.length);
    // Vertices are shared by many triangles. Their gap is invariant until
    // the next solve. Store the predicate directly without f32 narrowing.
    for(let i=0;i<pos.count;i++)moved[i]=gap(3*i)>.35;
    for(let j=0;j<ix.length;j+=3){
      const a=ix[j],b=ix[j+1],c=ix[j+2],stamp=clear[j/3];
      if(moved[a]||moved[b]||moved[c]||
          ((changed[a]>stamp||changed[b]>stamp||changed[c]>stamp)&&contact(3*a,3*b,3*c))){
        omit++;continue;
      }
      remap[count/3]=j/3;
      trim[count++]=ix[j];trim[count++]=ix[j+1];trim[count++]=ix[j+2];
    }
    if(omit){
      if(!count)throw new Error("No exterior garment surface for "+item.id);
      const index=work.index??=new T.BufferAttribute(trim,1).setUsage(T.DynamicDrawUsage);
      index.count=count;
      index.needsUpdate=true;
      g.setIndex(index);
      g.setDrawRange(0,count);
      g.userData.sourceTriangles=remap;
    }
    const sheet=transit?.get(item);
    for(let i=0;i<ar.length;i++){
      const correction=ar[i]-before[i];
      if(!correction)continue;
      if(sheet){sheet.p[i]=ar[i];sheet.v[i]=0}
      else item.freeWorld[i]=ar[i]/unit;
    }
    pos.needsUpdate=true;
    g.boundingBox=g.boundingSphere=null;
    g.computeVertexNormals();
    if(seam){
      const n=g.attributes.normal.array;
      for(let i=0;i<seam.length;i+=2){
        const a=3*seam[i],b=3*seam[i+1];
        q.fromArray(n,a).add(r.fromArray(n,b)).normalize();
        q.toArray(n,a);q.toArray(n,b);
      }
    }
  }
  let prepared=false;
  const solve=(transit,contactFit=false,dt=0)=>{
    frame++;
    if(!prepared)build();prepared=false;
    sim.garmentContactObserver?.(sim);
    for(const it of sim.list)if(it.cloth&&it.o.visible&&it.freeWorld&&it.o.geometry.index&&!sim.pairedLower?.verified?.(it))resolve(it,transit,contactFit,dt);
  };
  solve.prepare=()=>{build();prepared=true};
  solve.prepareAsync=async()=>{await build(true);prepared=true};
  // Apply the same posed-skin contact correction to actual material nodes
  // before rendering. A previous exterior node supplies the continuous
  // collision side; no position is attached to a body point.
  solve.movingArms=()=>moving;
  // Actual immutable generation identity of the native sampled barrier.
  // The field is copied by the numerical encoder; no posed samples or
  // changed motion can reuse an earlier native generation.
  solve.deviceOccupancy=()=>valid?{
    revision:occupancyRevision,nx,ny,nz,unit,scale,ox,oy,oz,
    field:field.subarray(0,slab*nz),
    arms:moving?arms.filter(a=>a.active).map(a=>[a.dx,a.dy,a.dz,a.cx,a.cy,a.cz,a.r2,a.x,a.y,a.z,a.X,a.Y,a.Z]):[]
  }:null;

  solve.projectParticle=occupancyParticleProjector(()=>({scale,unit,ox,oy,oz,moving}),relativeStart,sample,(a,b)=>solve.limit(a,b));
  const da=vec(),db=vec(),axis=vec();
  solve.reconcileParticles=(p,config,prior)=>{
    const {edges,stride,extension}=config;
    // The original numeric extension bound is available only on knit,
    // outer and fitted native fabrics; trousers have no rigid strain cap.
    // A single symmetric pass reconciles tensile outliers against contact.
    const cap=extension??1;
    for(let pass=0;pass<2;pass++)for(let k=pass?edges.length-stride:0;k>=0&&k<edges.length;k+=pass?-stride:stride){
      const a=edges[k],b=edges[k+1],target=edges[k+2]*cap;
      if(!(target>0)||!edges[k+3])continue;
      const dx=p[b]-p[a],dy=p[b+1]-p[a+1],dz=p[b+2]-p[a+2],length=Math.hypot(dx,dy,dz);
      if(length<=target)continue;
      const gain=Math.min(1,Math.abs(edges[k+3]))*(extension===null?.15:.5);
      axis.set(dx,dy,dz).multiplyScalar(gain*(length-target)/length);
      da.copy(axis);db.copy(axis).negate();
      solve.projectParticle(p,a,da,prior);solve.projectParticle(p,b,db,prior);
      for(let j=0;j<3;j++){p[a+j]+=da.getComponent(j);p[b+j]+=db.getComponent(j);prior[a+j]=p[a+j];prior[b+j]=p[b+j]}
    }
  };
  // Reject a pointer target at first entry, before any drag, stick or
  // warp constraints get to pull the pattern through to the opposite side.
  solve.limit=(from,to)=>limitOccupancy(scale,unit,nx,ny,nz,ox,oy,oz,sample,point,m=>new FitGeometryError(m),from,to);
  // Project a user's requested displacement along the exterior. The
  // incremental sweep uses the same occupancy field as the cloth collision
  // solver, so it cannot tunnel to the far side of a limb. Each inward
  // increment is redirected along the local tangent, not discarded.
  solve.slide=(from,to)=>{
    const s=scale*unit;
    if(!(s>0))return;
    const delta=to.clone().sub(from),n=Math.min(1024,Math.max(1,Math.ceil(2*s*delta.length())));
    const step=delta.divideScalar(n),current=from.clone(),candidate=vec(),normal=vec(),motion=vec();
    const depth=p=>sample(p.x*s+ox,p.y*s+oy,p.z*s+oz);
    function outward(p){
      const x=p.x*s+ox,y=p.y*s+oy,z=p.z*s+oz,h=.8;
      return normal.set(sample(x-h,y,z)-sample(x+h,y,z),
        sample(x,y-h,z)-sample(x,y+h,z),
        sample(x,y,z-h)-sample(x,y,z+h)).normalize();
    }
    for(let i=0;i<n;i++){
      candidate.copy(current).add(step);
      if(depth(candidate)<=.32){current.copy(candidate);continue}
      outward(candidate);
      if(normal.lengthSq()<.5)continue;
      motion.copy(step);
      const into=motion.dot(normal);
      if(into<0)motion.addScaledVector(normal,-into);
      candidate.copy(current).add(motion);
      // The curved surface can bend into a straight-line tangent. A small
      // outward projection keeps the target on the same exterior shell.
      for(let j=0;j<4;j++){
        const d=depth(candidate);
        if(d<=.24)break;
        outward(candidate);
        if(normal.lengthSq()<.5)break;
        candidate.addScaledVector(normal,Math.min(.8,d-.16)/s);
      }
      if(depth(candidate)>.32)continue;
      const safe=candidate.clone();
      solve.limit(current,safe);
      if(safe.distanceTo(candidate)<=1e-5)current.copy(candidate);
      else current.copy(safe);
    }
    to.copy(current);
  };
  solve.openPanel=item=>resolve(item,null,true);
  solve.restorePanel=item=>{
    const w=cache.get(item),g=item.o.geometry;
    if(w&&g.index!==w.original){g.setIndex(w.original);g.setDrawRange(0,Infinity);delete g.userData.sourceTriangles}
  };
  solve.reset=()=>{frame++;valid=false;moving=false;prepared=false};
  solve.replacePattern=(item,index)=>{
    cache.delete(item);const geo=item.o.geometry;
    geo.setIndex(index);geo.userData.garmentPattern=geo.index.array.slice();geo.setDrawRange(0,geo.index.count);
    delete geo.userData.sourceTriangles;geo.boundingBox=geo.boundingSphere=null;
  };
  solve.checkpoint=()=>{
    const results=[];
    for(const [i,it] of sim.list.entries()){
      const work=cache.get(it);
      if(!work||!it.o.visible)continue;
      const {prior,rawPrior,sweepUntil,carrying,frame,trim,remap,index,original}=work;
      const trimmed=original!==it.o.geometry.index;
      results.push({i,prior,rawPrior,sweepUntil,carrying,frame,
        ...(trimmed&&{trim,remap,count:index.count})});
    }
    return {frame,valid,previous,prepared,results,nx,ny,nz,slab,ox,oy,oz,scale,moving,arms,
      field:valid?field.subarray(0,slab*nz):null};
  };
  solve.restoreCheckpoint=row=>{
    if(row.previous.length!==previous.length||row.valid&&row.field.length!==row.slab*row.nz)
      throw RangeError('Garment skin dimensions changed');
    solve.restore();topology();
    ({frame,valid,prepared,nx,ny,nz,slab,ox,oy,oz,scale}=row);
    previous.set(row.previous);xyz.set(previous);
    if(valid)field=row.field;
    if(row.arms.length!==arms.length||arms.some((a,i)=>a.start!==row.arms[i].start||a.end!==row.arms[i].end))
      throw RangeError('Garment arm support topology changed');
    moving=row.moving;
    for(let i=0;i<arms.length;i++){
      // A later rejected arm sweep can have additional active bounds
      // that were absent at the accepted parent. Restore the complete
      // field set, not only overlapping values.
      for(const k of Object.keys(arms[i]))if(!Object.hasOwn(row.arms[i],k))delete arms[i][k];
      Object.assign(arms[i],row.arms[i]);
    }
    for(const r of row.results){
      const it=sim.list[r.i],work=cache.get(it);
      if(!work||work.rawPrior.length!==r.rawPrior.length)throw RangeError('Garment contact binding changed');
      Object.assign(work,{prior:r.prior,rawPrior:r.rawPrior,sweepUntil:r.sweepUntil,carrying:r.carrying,frame:r.frame});
      if(r.trim){
        work.trim=r.trim;work.remap=r.remap;
        const g=it.o.geometry;
        work.index=new T.BufferAttribute(work.trim,1).setUsage(T.DynamicDrawUsage);
        work.index.count=r.count;g.setIndex(work.index);g.setDrawRange(0,r.count);
        g.userData.sourceTriangles=work.remap;
      }
    }
  };
  solve.restore=()=>{
    for(const it of sim.list){
      const work=cache.get(it),g=it.o.geometry;
      if(work&&g.index!==work.original){
        g.setIndex(work.original);
        g.setDrawRange(0,Infinity);
        delete g.userData.sourceTriangles;
      }
    }
  };
  return solve;
}

// Color in the flat pattern's rest coordinates. This keeps the print on the
// material through draping, live grips, playback and Cycles vertex export.
function dye(look,upper,source,attribute){
  const [top,bottom,trim]=look.colors.map(hex=>new T.Color(hex));
  const base=upper?top:bottom,ink=new T.Color(),white=new T.Color(0xffffff);
  for(let i=0;i<attribute.count;i++){
    const x=source[3*i],y=source[3*i+1],z=source[3*i+2];
    const grain=Math.sin(x*362+y*1041+z*793)*.028;
    ink.copy(base);
    if(upper){
      if(look.cut==='gymnastics'&&y<1.03+.46*x)ink.copy(bottom);
      let accent=0;
      switch(look.pattern){
        case 'stripe':accent=Math.cos((y-.014)*106)>.56?.94:0;break;
        case 'chevron':accent=Math.abs(y-1.126-Math.abs(x)*.57)<.018?.96:0;break;
        case 'arc':accent=Math.abs(y-1.15-3.6*(x+.04)**2)<.018?.92:0;break;
        case 'rib':accent=.13*(1+Math.cos(367*x));break;
        case 'piping':accent=Math.abs(x)>.113||y>1.283||y<1.011?.86:0;break;
        case 'fleck':accent=Math.sin(i*13.443+x*33+z*105)>.984?.42:0;break;
      }
      ink.lerp(trim,accent);
    }else if(look.leg==='jeans'){
      // Denim twill, lighter at the knee, dark at the waistband and cuffs.
      const worn=Math.exp(-((y-.45)**2)/.022)*Math.max(0,z*6);
      ink.lerp(white,.10*worn);
      ink.multiplyScalar((y>.90||y<.082?.73:1)+.054*Math.cos(465*(x+y)));
    }else if(y>.914||look.cut==='athletic'&&Math.abs(x)>.153)ink.lerp(trim,.7);
    ink.multiplyScalar(1+grain);
    attribute.setXYZ(i,ink.r,ink.g,ink.b);
  }
  attribute.needsUpdate=true;
}

// The pleated overskirt spans both leg panels. Bind each fold to the
// outermost pattern samples once, then follow their solved positions (including
// carried cloth), bridging the split between the two shorts legs. No duplicate
// body or leg mesh and no second particle solver.
function skirtBindings(items,columns,rows){
  const bins=Array.from({length:rows+1},()=>[]);
  let low=Infinity,high=-Infinity;
  for(const it of items)for(let i=1,source=it.fitOriginalSource??it.source;i<source.length;i+=3){
    low=Math.min(low,source[i]);high=Math.max(high,source[i]);
  }
  for(const it of items)for(let i=0,source=it.fitOriginalSource??it.source,o=it.o;i<source.length;i+=3){
    const row=Math.round(rows*(high-source[i+1])/(high-low||1));
    bins[row].push({position:o.geometry.attributes.position,index:i/3,x:source[i],y:source[i+1],z:source[i+2]});
  }
  return bins.map((bin,r)=>{
    let samples=bin;
    for(let offset=1;!samples.length&&offset<=rows;offset++){
      samples=bins[r-offset]?.length?bins[r-offset]:bins[r+offset]??[];
    }
    // A support direction may pick the same vertex many times at a
    // corner, or jump across the entire front of both legs. Resample
    // the hull by polar angle before transferring it to the live mesh.
    const hull=new Set();
    for(let c=0;c<columns*2;c++){
      const a=Math.PI*c/columns,dx=Math.sin(a),dz=Math.cos(a);
      let best=-Infinity,point;
      for(const s of samples){
        const dot=s.x*dx+s.z*dz;
        if(dot>best){best=dot;point=s}
      }
      hull.add(point);
    }
    const ring=[...hull];
    const cx=ring.reduce((x,p)=>x+p.x,0)/ring.length;
    const cz=ring.reduce((z,p)=>z+p.z,0)/ring.length;
    const turn=2*Math.PI;
    for(const p of ring)p.angle=(Math.atan2(p.x-cx,p.z-cz)+turn)%turn;
    ring.sort((a,b)=>a.angle-b.angle);
    return Array.from({length:columns},(_,c)=>{
      const angle=turn*c/columns;
      const i=ring.findIndex(p=>p.angle>angle);
      const b=ring[i<0?0:i],a=ring[i<=0?ring.length-1:i-1];
      const start=i===0?a.angle-turn:a.angle;
      const end=i<0?b.angle+turn:b.angle;
      return {a,b,weight:(angle-start)/(end-start||1)};
    });
  });
}

function clothTube(model,name,columns,rows){
  const g=new T.PlaneGeometry(1,1,columns,rows);
  const p=g.attributes.position,colors=new T.BufferAttribute(new Float32Array(p.count*3),3);
  g.setAttribute('color',colors);
  const mesh=new T.Mesh(g,new T.MeshStandardMaterial({vertexColors:true,side:T.DoubleSide,roughness:.79}));
  mesh.name=name;mesh.visible=false;mesh.castShadow=mesh.receiveShadow=true;
  model.add(mesh);
  return {mesh,draw(sample){
    mesh.visible=true;
    for(let r=0,i=0;r<=rows;r++)for(let c=0;c<=columns;c++,i++){
      sample(i,r,c%columns,r/rows,c*2*Math.PI/columns,p,colors);
    }
    p.needsUpdate=colors.needsUpdate=true;
    g.computeVertexNormals();g.boundingBox=g.boundingSphere=null;
  }};
}

// Only transfer state when resizing the same sewn pattern. A fit changes
// the rest metric but does not add fabric or erase the material history.
// Chart connectivity is fixed for the lifetime of this panel.
export function refitSkirtShell(rest,columns,rows,factors,material,previous=null){
  const next=authoredTube(rest,columns,rows,factors,unit,material);
  const source=previous??(neutralSize(factors)?next:authoredTube(rest,columns,rows,neutralFit(),unit,material));
  if(source.inv.length!==next.inv.length||source.tris.length!==next.tris.length)
    throw new FitGeometryError('Incompatible skirt topology');
  if(source!==next)next.inv=source.inv.slice();
  if(previous?.m.relaxedStrain&&next.m.relaxedStrain){
    const memory=previous.m.relaxedStrain;
    next.m.relaxedStrain=memory.slice();
    for(let i=0;i<next.tris.length;i++)for(let k=0;k<3;k++)next.tris[i].q[k]=memory[i*3+k];
  }
  return next;
}

// Independent open skirt sewn to its own underlying waistband. The existing
// authored pleated cut supplies rest material, not a continually imposed
// shape from the two-leg shorts. Its hem and all lower nodes are free.
function skirtPanel(model,sim,tube){
  const columns=72,rows=12,n=(rows+1)*columns;
  const item={o:tube.mesh,id:'open-skirt',cloth:true,freeWorld:new Float32Array(tube.mesh.geometry.attributes.position.count*3)};
  item.contactPartners=new Int32Array(tube.mesh.geometry.attributes.position.count).fill(-1);
  for(let r=0;r<=rows;r++){const a=r*(columns+1),b=a+columns;item.contactPartners[a]=b;item.contactPartners[b]=a;}
  const bindings=new Map(),ink=new T.Color(),p=new Float32Array(n*3),v=new Float32Array(n*3),prior=new Float32Array(n*3),rest=new Float32Array(n*3);
  const q=vec(),a=vec(),b=vec(),center=vec(),correction=vec(),support=vec();
  const edges=[],index=(r,c)=>3*(r*columns+(c+columns)%columns);
  for(let r=0;r<=rows;r++)for(let c=0;c<columns;c++){
    const i=index(r,c);
    edges.push([i,index(r,c+1),.85],[i,index(r,c+2),.10]);
    if(r){edges.push([i,index(r-1,c),.90],[i,index(r-1,c+1),.32],[i,index(r-1,c-1),.32])}
    if(r>1)edges.push([i,index(r-2,c),.10]);
  }
  let previousKey,previousFactors,lengths,shell;
  function sample(ring,c,live){
    const {a:aa,b:bb,weight}=ring[(c+columns)%columns];
    if(live)return a.fromBufferAttribute(aa.position,aa.index).lerp(b.fromBufferAttribute(bb.position,bb.index),weight);
    return a.set(aa.x,aa.y,aa.z).lerp(b.set(bb.x,bb.y,bb.z),weight);
  }
  function material(rings){
    // Reconstruct the existing authored skirt cut once in its material
    // reference space, including pleats, using the shorts only as a source
    // of initial design dimensions and the real sewn waistband.
    for(let r=0;r<=rows;r++){
      center.set(0,0,0);
      for(let c=0;c<columns;c++)center.add(sample(rings[r],c,false));
      center.divideScalar(columns);
      const t=r/rows;
      for(let c=0;c<columns;c++){
        const angle=c*2*Math.PI/columns,fold=.5+.5*Math.cos(angle*18);
        q.copy(sample(rings[r],c,false)).sub(center).multiplyScalar(1.045+t*(.17+fold*.10)).add(center);
        if(r===0)q.addScaledVector(support.copy(sample(rings[r],c,false)).sub(sample(rings[1],c,false)),.25);
        if(t>.5)q.addScaledVector(support.copy(sample(rings[r],c,false)).sub(sample(rings[0],c,false)),(t-.5)*.25);
        q.divideScalar(unit).toArray(rest,index(r,c));
      }
    }
  }
  function solve(rings,factors,dt,contact){
    const waistCenter=vec();for(let c=0;c<columns;c++)waistCenter.add(sample(rings[0],c,true));waistCenter.divideScalar(columns).divideScalar(unit);
    const restCenter=vec();for(let c=0;c<columns;c++)restCenter.add(q.fromArray(rest,index(0,c)));restCenter.divideScalar(columns);
    const change=!previousFactors||!sameFit(previousFactors,factors);
    if(change){
      const before=previousFactors||neutralFit();
      const lower=outfitIdentities(previousKey)?.bottom??previousKey;
      const metric=looks.get(lower)?.bottomMechanics==='metric';
      // Prepare the resize off the live particle buffer. For extreme
      // fits even a finite axis factor can overflow Float32 coordinates.
      const proposed=p.slice();
      // Resize in the skirt's existing material frame on the current pose,
      // leaving future shape to the actual contact and elastic solver.
      for(let r=0;r<=rows;r++)for(let c=0;c<columns;c++){
        const i=index(r,c);
        if(!previousFactors){for(let j=0;j<3;j++)proposed[i+j]=waistCenter.getComponent(j)+(rest[i+j]-restCenter.getComponent(j))*factors[j];}
        else if(metric){
          // A rest-offset translation assumes the current cloth is still
          // aligned with the original pattern. On a draped return from a
          // wide fit this could send the hem through the opposite skin.
          // Transform the current offsets and sweep from the old pose.
          if(!r)continue;
          for(let j=0;j<3;j++)correction.setComponent(j,
            (p[i+j]-waistCenter.getComponent(j))*(factors[j]/before[j]-1));
          if(contact)contact.project(p,i,correction,p);
          for(let j=0;j<3;j++)proposed[i+j]+=correction.getComponent(j);
        }else for(let j=0;j<3;j++)proposed[i+j]+= (rest[i+j]-restCenter.getComponent(j))*(factors[j]-before[j]);
      }
      const resizedLengths=edges.map(([a,b])=>Math.hypot((rest[a]-rest[b])*factors[0],(rest[a+1]-rest[b+1])*factors[1],(rest[a+2]-rest[b+2])*factors[2]));
      if(!resizedLengths.every(Number.isFinite)||!proposed.every(Number.isFinite))
        throw new FitGeometryError('Requested skirt material geometry cannot be represented in native coordinates');
      const resizing=!!previousFactors;
      // Authored clothes without a qualified metric pattern keep their
      // original rest lengths and fitted solver. Opt in per authored mesh.
      shell=metric?
        refitSkirtShell(rest,columns,rows,factors,wardrobeMaterial(previousKey,'bottom'),resizing?shell:null):null;
      if(!shell||!resizing)v.fill(0);
      p.set(proposed);prior.set(p);previousFactors=factors.slice();
      lengths=resizedLengths;
    }
    if(!lengths.every(Number.isFinite)||!p.every(Number.isFinite))throw new FitGeometryError('Requested skirt material geometry cannot be represented in native coordinates');
    if(!(dt>0))return;
    const steps=Math.max(1,Math.ceil(dt*100)),h=dt/steps,gravity=9.81/unit,damp=Math.exp(-h*(shell?.r.drag??8));
    const pelvis=sim.joints.Pelvis.getWorldPosition(vec()).applyMatrix4(sim.root.matrixWorld.clone().invert()).divideScalar(unit);
    for(let step=0;step<steps;step++){
      prior.set(p);
      for(let i=columns*3;i<p.length;i+=3){v[i]*=damp;v[i+1]=v[i+1]*damp-gravity*h;v[i+2]*=damp;for(let j=0;j<3;j++)p[i+j]+=v[i+j]*h}
      for(let c=0;c<columns;c++){
        const k=index(0,c),target=sample(rings[0],c,true).divideScalar(unit);
        // Spread actual motion of the sewn edge over the native substeps.
        // At the end of the interval it still coincides with the real ring.
        if(shell&&step+1<steps)q.fromArray(prior,k).lerp(target,1/(steps-step)).toArray(p,k);
        else target.toArray(p,k);
      }
      if(shell){
        const state=shell.m;
        for(let i=0;i<n;i++){
          state.p[i].fromArray(p,3*i).multiplyScalar(unit);
          state.prev[i].fromArray(prior,3*i).multiplyScalar(unit);
        }
        beginShell(shell,h);
        for(let pass=0;pass<4;pass++){
          solveShell(shell,h);
          for(let k=columns;k<n;k++){
            const i=3*k;
            q.copy(state.p[k]).divideScalar(unit).toArray(p,i);
            if(contact){
              correction.set(0,0,0);contact.project(p,i,correction,prior);
              for(let j=0;j<3;j++)p[i+j]+=correction.getComponent(j);
              state.p[k].fromArray(p,i).multiplyScalar(unit);
            }
          }
        }
        endShell(shell,h);
      }else{
        for(let pass=0;pass<4;pass++){
          for(let k=0;k<edges.length;k++){
            const e=pass&1?edges.length-1-k:k,[a,b,gain]=edges[e],len=lengths[e];
            const dx=p[b]-p[a],dy=p[b+1]-p[a+1],dz=p[b+2]-p[a+2],d=Math.hypot(dx,dy,dz);
            if(d<1e-7)continue;
            const freeA=a>=columns*3,freeB=b>=columns*3,weight=(freeA?1:0)+(freeB?1:0);if(!weight)continue;
            const stretch=(1-len/d)*gain/weight;
            if(freeA){p[a]+=dx*stretch;p[a+1]+=dy*stretch;p[a+2]+=dz*stretch}
            if(freeB){p[b]-=dx*stretch;p[b+1]-=dy*stretch;p[b+2]-=dz*stretch}
          }
          if(contact)for(let i=columns*3;i<p.length;i+=3){correction.set(0,0,0);contact.project(p,i,correction,prior);for(let j=0;j<3;j++)p[i+j]+=correction.getComponent(j)}
        }
      }
      for(let i=columns*3;i<p.length;i++)v[i]=(p[i]-prior[i])/h;
    }
    // The posed cross-sections need one actual sample per displayed step,
    // not one full scan per spring iteration. The ordinary skin collision
    // above still runs on every substep.
    supportOpenRows(sim,p,v,rest,(r,c)=>index(rows-r,c),rows+1,columns,pelvis.y,1,true);
  }
  return {mesh:tube.mesh,update(look,lower,key,state,dt,contact){
    const bindingKey=look.bottom;
    if(!bindings.has(bindingKey))bindings.set(bindingKey,skirtBindings(lower,columns,rows));
    const rings=bindings.get(bindingKey),base=new T.Color(look.colors[1]),trim=new T.Color(look.colors[2]);
    if(previousKey!==key){previousKey=key;previousFactors=null;material(rings)}
    const factors=fitDimensions(state.wardrobeFitScales||{},key,outfitIdentities(key)).bottom;
    solve(rings,factors,dt,contact);
    contact?.restore(item);
    tube.draw((i,r,c,t,a,p0,color)=>{
      const k=index(r,c),fold=.5+.5*Math.cos(a*18);p0.setXYZ(i,p[k]*unit,p[k+1]*unit,p[k+2]*unit);
      item.freeWorld.set(p.subarray(k,k+3),3*i);
      const check=look.pattern==='check'?.28*(Math.floor(c/3)%2+r%2):0;
      ink.copy(base).lerp(trim,r===0||r===rows-1?.74:check).multiplyScalar(.91+.09*fold);
      color.setXYZ(i,ink.r,ink.g,ink.b);
    });
    if(contact){
      contact.resolve(item);
      // Here the render grid is the material grid (the last column is the
      // duplicate seam). Feed the resolved surface back to the actual
      // particles, preserving tangential velocity and a continuous seam.
      for(let row=0;row<=rows;row++)for(let col=0;col<columns;col++){
        const k=index(row,col),i=3*(row*(columns+1)+col);
        correction.fromArray(item.freeWorld,i);

        q.fromArray(p,k);support.copy(correction).sub(q);
        if(support.lengthSq()>1e-10){
          correction.toArray(p,k);support.normalize();
          const normal=v[k]*support.x+v[k+1]*support.y+v[k+2]*support.z;
          if(normal<0){v[k]-=normal*support.x;v[k+1]-=normal*support.y;v[k+2]-=normal*support.z;}
        }

      }
      const g=tube.mesh.geometry;g.attributes.position.needsUpdate=true;g.computeVertexNormals();g.boundingBox=g.boundingSphere=null;
    }
  }};
}

// The rig's Tee is a sleeveless cotton panel. Cut two short sleeves around
// the live upper arms, with a shoulder cap and a contrasting bound cuff.
function teeSleeve(model,joints,side){
  const tube=clothTube(model,'T-shirt sleeve '+side,32,8);
  const start=vec(),axis=vec(),front=vec(),across=vec(),point=vec(),radial=vec();
  return {mesh:tube.mesh,update(look){
    start.setFromMatrixPosition(joints['UpperArm'+side].matrixWorld);
    axis.setFromMatrixPosition(joints['Forearm'+side].matrixWorld).sub(start);
    const length=axis.length();
    axis.normalize();
    front.set(0,0,1).transformDirection(joints.Chest.matrixWorld);
    if(Math.abs(front.dot(axis))>.97)front.set(1,0,0).transformDirection(joints.Chest.matrixWorld);
    across.crossVectors(axis,front).normalize();
    front.crossVectors(across,axis).normalize();
    const base=new T.Color(look.colors[0]),trim=new T.Color(look.colors[2]);
    tube.draw((i,r,c,t,a,p,color)=>{
      radial.copy(across).multiplyScalar(Math.sin(a)).addScaledVector(front,Math.cos(a));
      const radius=length*(.28-.044*t)*smooth(-.09,.26,t);
      point.copy(start).addScaledVector(axis,(t*.74-.235)*length).addScaledVector(radial,radius);
      p.setXYZ(i,point.x,point.y,point.z);
      const ink=r===7?trim:base;
      color.setXYZ(i,ink.r,ink.g,ink.b);
    });
  }};
}

export function wardrobeFinish(model,list,joints,sim){
  const panels=list.filter(it=>it.cloth&&it.source);
  const styled=new Map(),dyes=new WeakMap();
  // Stable topology across wardrobe changes. Start the solver lazily.
  const tube=clothTube(model,'Pleated overskirt',72,12);
  const sleeves=['L','R'].map(side=>teeSleeve(model,joints,side));
  let previous,skirt;
  function restore(){
    for(const [o,old] of styled){
      o.material=old.material;
      if(old.color)o.geometry.setAttribute('color',old.color);
      else o.geometry.deleteAttribute('color');
      old.dyed.dispose();
    }
    styled.clear();
  }
  return (key,lowerKey=key,layers,transferring=false,state={},dt=1/30,contact=null)=>{
    if(sim.wardrobeTextiles?.pattern)return;
    const upperLook=looks.get(outfitIdentities(key)?.top??key),lowerLook=looks.get(outfitIdentities(lowerKey)?.bottom??lowerKey);
    const signature=key+'|'+lowerKey+'|'+layers;
    if(previous!==signature){
      restore();
      previous=signature;
      if(upperLook||lowerLook)for(const it of panels){
        const {o,source}=it;
        const upper=upperPanel(it)||it.k==='Swim',look=upper?upperLook:lowerLook;
        if(!look||!o.visible)continue;
        const g=o.geometry,color=g.attributes.color,material=o.material;
        const dyed=material.clone();
        dyed.userData.roomDye=true;dyed.map=null;dyed.color.set(0xffffff);dyed.vertexColors=true;
        const fabric=wardrobeMaterial(upper?key:lowerKey,upper?'top':'bottom');
        dyed.roughness=fabric.roughness;
        dyed.userData.textile=fabric.name;
        // Reuse the GPU buffer across swaps, including same-cut looks.
        let attribute=dyes.get(g);
        if(!attribute){
          attribute=new T.BufferAttribute(new Float32Array(g.attributes.position.count*3),3);
          dyes.set(g,attribute);
        }
        dye(look,upper,it.fitOriginalSource??source,attribute);
        styled.set(o,{material,color,dyed});
        g.setAttribute('color',attribute);o.material=dyed;
      }
    }
    if(skirt)skirt.mesh.visible=false;
    for(const s of sleeves)s.mesh.visible=false;
    if(lowerLook?.leg==='skirt'){
      const lower=panels.filter(it=>it.o.visible&&['Shorts','Band','Lime'].includes(it.k));
      if(lower.length){
        skirt??=skirtPanel(model,sim,tube);
        skirt.update(lowerLook,lower,lowerKey,state,dt,contact);
      }
    }
    if(!transferring&&upperLook?.cut==='tee'&&panels.some(it=>it.k==='Tee'&&it.o.visible)){
      for(const s of sleeves)s.update(upperLook);
    }
  };
}

// Scale the native cloth solver's material/rest configuration, never the
// avatar transform or final rendered vertices. Constraints retain stiffness,
// seams, particle mass, collision thickness and contact topology.
const fitUnit=.0024;
export class FitGeometryError extends RangeError{constructor(message){super(message);this.name='FitGeometryError'}}
const validFitFactor=n=>Number.isFinite(n)&&n>0;
const validOr=(n,d=1)=>validFitFactor(n)?n:d;
const fitFactor=(stored,slot,id)=>validOr(stored?.[slot]?.[id],validOr(stored?.defaults?.[slot]?.[id]?.uniform));
const fitAxes=(stored,slot,id)=>['width','length','depth'].map(axis=>fitFactor(stored,slot,id)*validOr(stored?.[slot+'Axes']?.[id]?.[axis],validOr(stored?.defaults?.[slot]?.[id]?.[axis])));
const fitKey=(outfit,identities)=>identities?(identities.top===identities.bottom&&identities.top!=='none'?identities.top:identities.top==='Pink'&&identities.bottom==='Short'?'Short':'Custom~'+identities.top+'~'+identities.bottom):outfit;
export function fitScales(stored,outfit,identities){
  const s=fitFactor(stored,'whole',fitKey(outfit,identities));
  return identities?{top:fitFactor(stored,'top',identities.top)*s,bottom:fitFactor(stored,'bottom',identities.bottom)*s}:{top:s,bottom:s};
}
const neutralFit=()=>[1,1,1];
const sameFit=(a,b)=>a.every((v,i)=>v===b[i]);
const neutralSize=s=>sameFit(s,[1,1,1]);
const placed=s=>s.map(v=>Math.max(1,v));
export function fitDimensions(stored,outfit,identities){
  const w=fitAxes(stored,'whole',fitKey(outfit,identities));
  if(!identities)return {top:w,bottom:w};
  const scale=id=>id.map((v,i)=>v*w[i]);
  return {top:scale(fitAxes(stored,'top',identities.top)),bottom:scale(fitAxes(stored,'bottom',identities.bottom))};
}
function fitAnchor(rest,role=null,roles=null,pants=false){
  let lo=Infinity,hi=-Infinity,minX=Infinity,maxX=-Infinity,minZ=Infinity,maxZ=-Infinity;
  for(let i=0;i<rest.length;i+=3){
    if(roles&&roles[i/3]!==role)continue;
    lo=Math.min(lo,rest[i+1]);hi=Math.max(hi,rest[i+1]);
    minX=Math.min(minX,rest[i]);maxX=Math.max(maxX,rest[i]);minZ=Math.min(minZ,rest[i+2]);maxZ=Math.max(maxZ,rest[i+2]);
  }
  // Garments enlarge from the actual upper opening; pelvis-local trouser
  // patterns use signed side coordinates and the pelvis X axis at zero.
  return Number.isFinite(hi)?[pants?0:(minX+maxX)/2,hi,(minZ+maxZ)/2]:[0,0,0];
}
function fitScaled(base,origin,s){
  const a=base.slice();
  if(neutralSize(s))return a;
  for(let i=0;i<a.length;i++)a[i]=origin[i%3]+(base[i]-origin[i%3])*s[i%3];
  if(!a.every(Number.isFinite))throw new FitGeometryError('Fit scale exceeds native cloth coordinates');
  return a;
}
function fitLengths(base,stride,rest,configured,factor=null){
  const out=base.slice();
  for(let i=0;i<out.length;i+=stride){
    const a=base[i],b=base[i+1];
    {
      const d=(v)=>Math.hypot(v[a]-v[b],v[a+1]-v[b+1],v[a+2]-v[b+2]);
      const old=d(rest),axis=typeof factor==='function'?factor(a,b):factor;
      // Compute anisotropic edge vectors directly rather than subtracting
      // two tiny positions next to a large origin (precision cancellation).
      const next=axis?Math.hypot((rest[a]-rest[b])*axis[0],(rest[a+1]-rest[b+1])*axis[1],(rest[a+2]-rest[b+2])*axis[2]):d(configured);
      if(old>0){out[i+2]=base[i+2]*(next/old);if(base[i+2]>0&&!(out[i+2]>0))throw new FitGeometryError('Requested material edge length cannot be represented by the native cloth solver');}
    }
  }
  if(!out.every(Number.isFinite))throw new FitGeometryError('Fit scale exceeds native cloth constraints');
  return out;
}
function fitScaledVector(base,s){const out=base.map((x,i)=>x*s[i%3]);if(!out.every(Number.isFinite))throw new FitGeometryError('Fit scale exceeds native cloth geometry');return out;}
function fitCopy(a,b){if(a&&b)a.set(b)}
export function createNativeFitSizer(sim,identities,slots,upperPanel){
  const originals=new WeakMap(),sources=new WeakMap(),activeSources=new Set();
  const remember=(obj,build)=>{let row=originals.get(obj);if(!row){row=build();originals.set(obj,row)}return row};
  function upper(g,s){
    if(neutralSize(s)&&!originals.has(g))return false;
    const o=remember(g,()=>({rest:g.rest.slice(),edges:g.edges.slice(),constraint:g.constraint.slice(),meshes:g.meshes.map(m=>[m,m.rest.slice()]),scale:neutralFit()}));
    if(sameFit(o.scale,s))return false;
    // Native hard post-contact strainLimit uses G.edges, independent of its
    // elastic G.constraint. Keep the authored contact envelope when the
    // relaxed cloth is undersized, but use exact reduced rest lengths for
    // elastic relaxation; it can stretch against skin instead of tearing.
    const center=fitAnchor(o.rest),placement=placed(s),rest=fitScaled(o.rest,center,placement),relaxed=fitScaled(o.rest,center,s),edges=fitLengths(o.edges,5,o.rest,rest,placement),constraints=fitLengths(o.constraint,6,o.rest,relaxed,s),meshes=o.meshes.map(([m,a])=>[m,fitScaled(a,center,placement)]);
    g.openHemMaterial={rest:o.rest,factors:s,length:s[1],topology:upperTubeTopology(g)};g.fitContactEdges={edges,stride:5,extension:1.17};fitCopy(g.rest,rest);fitCopy(g.edges,edges);fitCopy(g.constraint,constraints);for(const [m,a] of meshes)fitCopy(m.rest,a);o.scale=s;return true;
  }
  function pants(g,s){
    if(neutralSize(s)&&!originals.has(g))return false;
    const o=remember(g,()=>({rest:g.P.slice(),dist:g.dist.slice(),sewn:g.sewn.slice(),panels:g.panels.map(p=>[p,p.attr.slice()]),scale:neutralFit()}));
    if(sameFit(o.scale,s))return false;
    const center=fitAnchor(o.rest,null,null,true),placement=placed(s),rest=fitScaled(o.rest,center,placement),relaxed=fitScaled(o.rest,center,s),dist=fitLengths(o.dist,5,o.rest,relaxed,s),sewn=fitLengths(o.sewn,4,o.rest,relaxed,s);
    const panels=o.panels.map(([p,a])=>{const n=a.slice();for(let k=0;k<n.length;k+=4){if(p.data[k*2+7]===2)continue;n[k]*=Math.max(placement[0],placement[2]);n[k+1]*=placement[1]}if(!n.every(Number.isFinite))throw new FitGeometryError('Fit scale exceeds native binding');return [p,n]});
    g.fitContactEdges={edges:fitLengths(o.dist,5,o.rest,rest,placement),stride:5,extension:null};fitCopy(g.P,rest);fitCopy(g.dist,dist);fitCopy(g.sewn,sewn);for(const [p,a] of panels)fitCopy(p.attr,a);o.scale=s;return true;
  }
  function outer(g,s){
    if(neutralSize(s)&&!originals.has(g))return false;
    const o=remember(g,()=>({rest:g.S.slice(),edges:g.E.slice(),span:g.span.slice(),pieces:g.pieces.map(p=>[p,p.src?.slice(),p.d?.slice()]),scale:neutralFit()}));
    if(sameFit(o.scale,s))return false;
    const center=fitAnchor(o.rest),placement=placed(s),rest=fitScaled(o.rest,center,placement),relaxed=fitScaled(o.rest,center,s),edges=fitLengths(o.edges,4,o.rest,relaxed,s),span=fitLengths(o.span,3,o.rest,rest,placement);
    // Outer solver shares its elastic edge and strain-limit arrays. Its
    // documented native hard projection applies only to gain >= .7.
    // For contracted edges, increase compliance by the measured required
    // material extension; opt out of that rigid cap using its own threshold.
    for(let i=0;i<edges.length;i+=4)if(edges[i+2]<o.edges[i+2]&&edges[i+3]>=.7)
      edges[i+3]=Math.min(.699999,edges[i+3]*edges[i+2]/o.edges[i+2]);
    const pieces=o.pieces.map(([p,a,d])=>[p,a&&fitScaled(a,center,placement),d&&fitScaledVector(d,placement)]);
    g.openHemMaterial={rest:o.rest,factors:s,length:s[1],topology:outerTubeTopology(g)};g.fitContactEdges={edges:fitLengths(o.edges,4,o.rest,rest,placement),stride:4,extension:1.29};fitCopy(g.S,rest);fitCopy(g.E,edges);fitCopy(g.span,span);for(const [p,a,d] of pieces){fitCopy(p.src,a);fitCopy(p.d,d)}o.scale=s;return true;
  }
  function source(it){
    let o=sources.get(it);
    if(!o){o={rest:it.source.slice(),scale:neutralFit()};sources.set(it,o);it.fitOriginalSource=o.rest}
    return o;
  }
  function stretch(g,top,bottom,whole,used){
    if(neutralSize(top)&&neutralSize(bottom)&&!originals.has(g))return false;
    const o=remember(g,()=>{
      const roles=new Uint8Array(g.n);
      // Sheet parts describe actual independent native jersey/shorts nodes.
      // A swimsuit is one continuous article and uses one fit frame.
      for(const p of g.parts)roles.fill(whole?0:p.s.part==='Body'?0:1,p.start,p.start+p.s.sites.length);
      return {rest:g.rest.slice(),offset:g.offset.slice(),edges:g.edges.slice(),radius:g.radius,mat:g.mat,roles,top:neutralFit(),bottom:neutralFit()};
    });
    const topCenter=fitAnchor(o.rest,0,o.roles),bottomCenter=fitAnchor(o.rest,1,o.roles);
    const need=!sameFit(top,o.top)||!sameFit(bottom,o.bottom);
    if(need){
      const rest=o.rest.slice(),offset=o.offset.slice();
      for(let i=0;i<rest.length;i+=3){
        const role=o.roles[i/3],s=placed(role?bottom:top),c=role?bottomCenter:topCenter;
        for(let j=0;j<3;j++){rest[i+j]=c[j]+(o.rest[i+j]-c[j])*s[j];offset[i+j]=o.offset[i+j]+rest[i+j]-o.rest[i+j]}
      }
      if(!rest.every(Number.isFinite)||!offset.every(Number.isFinite))throw new FitGeometryError('Fit scale exceeds native fitted pattern');
      const relaxed=Float64Array.from(o.rest);for(let i=0;i<relaxed.length;i+=3){const role=o.roles[i/3],s=role?bottom:top,c=role?bottomCenter:topCenter;for(let j=0;j<3;j++)relaxed[i+j]=c[j]+(o.rest[i+j]-c[j])*s[j];}
      const localFactor=(a,b)=>o.roles[a/3]===o.roles[b/3]?(o.roles[a/3]?bottom:top):null;
      const edges=fitLengths(o.edges,4,o.rest,relaxed,localFactor);
      let required=1;for(let i=0;i<edges.length;i+=4)if(edges[i+2]>0)required=Math.max(required,o.edges[i+2]/edges[i+2]);
      // Preserve the native fitted solver's tensile energy and friction.
      // Expand only its post-contact hard extension limit by the measured
      // ratio needed to retain the original fitted surface.
      const stretch=o.mat.stretch*required;
      if(!Number.isFinite(stretch))throw new FitGeometryError('Requested material extension cannot be represented by the native cloth solver');
      g.mat=required===1?o.mat:{...o.mat,stretch};
      g.fitContactEdges={edges:fitLengths(o.edges,4,o.rest,rest,(a,b)=>{const f=localFactor(a,b);return f?placed(f):null}),stride:4,extension:o.mat.stretch};fitCopy(g.rest,rest);fitCopy(g.offset,offset);fitCopy(g.edges,edges);
      if(g.casing.length)g.radius=g.casing.reduce((sum,i)=>sum+Math.hypot(rest[i],rest[i+2]),0)/g.casing.length;
      else g.radius=o.radius;
      o.top=top;o.bottom=bottom;
    }
    let changed=need;
    for(const {it} of g.meshes){
      const upper=whole||upperPanel(it),s=placed(upper?top:bottom),c=upper?topCenter:bottomCenter;
      if(neutralSize(s)&&!sources.has(it))continue;
      used.add(it);const src=source(it);if(sameFit(src.scale,s))continue;
      fitCopy(it.source,fitScaled(src.rest,c.map(x=>x*fitUnit),s));src.scale=s;changed=true;
    }
    return changed;
  }
  return (state,upperKey,lowerKey=upperKey)=>{
    const weave=sim.weave;if(!weave)return false;
    const stored=state.wardrobeFitScales||{};
    const t=fitDimensions(stored,upperKey,identities(upperKey)).top,requestedBottom=fitDimensions(stored,lowerKey,identities(lowerKey)).bottom;
    // A skirt's loose open panel has its own material length. Its sewn
    // two-leg liner supports the waistband and retains uniform sizing, but
    // the skirt-only vertical axis does not lengthen the separate lining.
    const lowerLook=looks.get(identities(lowerKey)?.bottom??lowerKey);
    const b=lowerLook?.leg==='skirt'?[requestedBottom[0],fitScales(stored,lowerKey,identities(lowerKey)).bottom,requestedBottom[2]]:requestedBottom;
    const up=slots(upperKey).top,low=slots(lowerKey).bottom;
    let changed=false;const used=new Set();
    if(weave.upper?.active)changed=upper(weave.upper.active,t)||changed;
    if(weave.pants?.current)changed=pants(weave.pants.current,b)||changed;
    for(const g of weave.outer?.garments||[])if(g.awake&&g.S?.length)changed=outer(g,t)||changed;
    for(const c of weave.stretch?.groups||[])if(c.awake&&c.g){
      const whole=c.key==='Swim';
      const shared=c.key==='Sport'||c.key==='Base';
      const name=c.key==='Base'?'Studio':c.key;
      const ts=whole?t:shared&&up===name?t:neutralFit(),bs=whole?t:shared&&low===name?b:!shared?b:neutralFit();
      changed=stretch(c.g,ts,bs,whole,used)||changed;
    }
    for(const it of activeSources)if(!used.has(it)){
      const o=source(it);if(!neutralSize(o.scale)){fitCopy(it.source,o.rest);o.scale=neutralFit();changed=true}
    }
    activeSources.clear();for(const it of used)activeSources.add(it);
    return changed;
  };
}
