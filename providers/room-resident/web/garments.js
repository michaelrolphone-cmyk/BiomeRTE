import * as T from 'three';
import {patternWear,selected} from './ivory-cloud.js';
import {wardrobeSolver,authoredPiece,fitPiece,ringPattern,sewEdge,skinObstacle,projectSkin,FitGeometryError} from './wardrobe_textiles.js';
import {PRESETS} from './textile_presets.js';
import {stepCloth} from './textile_physics.js';
import {authoredTube} from './textile_shell.js';
import {contactRasterizer,rasterCPU,cachedContact} from './compute_contact.js';
import catalog from './objects.json' with {type:'json'};

const looks=new Map(Object.values(catalog).filter(it=>it.look).map(it=>[it.outfit,it.look]));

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
  for(const a of sim.wardrobeTextiles?.articles??[])if(a.item?.o.visible)active.set(a.item.o,a.item);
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
    const group=item.sewn?.m.id??(item.extension?item.id:solverGroup(kit,item,hit.faceIndex,outfit));
    hit.point.applyMatrix4(inverse);
    // The newer material mapping resolves a barycentric triangle sample
    // back to one pattern and region, even on overlapping folds. The grip
    // must already be active when the leg solver chooses its drag plane.
    const binding=!item.sewn&&!item.extension&&kit.materialPoint?.(sim,item,group,hit);
    if(!item.sewn&&!item.extension&&kit.materialPoint&&!binding)continue;
    const spot=hit.point.clone().divideScalar(unit);
    // A screen drag on worn cloth pulls along its material surface, not
    // through the body just because the viewing camera is oblique. Resolve
    // the actual picked face normal in the same local frame as the solver.
    const normal=hit.face?.normal?.clone().applyMatrix3(
      new T.Matrix3().getNormalMatrix(inverse.clone().multiply(item.o.matrixWorld))).normalize();
    if(normal&&normal.dot(localCamera.getWorldPosition(vec()).sub(hit.point))<0)normal.negate();
    if(item.sewn||item.extension){
      const {a,b,c}=hit.face,ids=item.sewn?[a,b,c]:[a,b,c].map(i=>i-Math.floor(i/(item.columns+1))-(i%(item.columns+1)===item.columns?item.columns:0));
      const nodes=ids.map(k=>(item.sewn?.m??item.m).p[k]);
      const w=new T.Triangle(...nodes).getBarycoord(hit.point,vec());
      if(!w)continue;
      const patch=ids.map((k,j)=>({i:3*k,weight:w.getComponent(j),offset:nodes[j].clone().divideScalar(unit).sub(spot)}));
      sim.contact15.pointer={hit:{patch,id:group},cursor:spot.clone(),prev:spot.clone()};
    }else if(!sim.contact15.setPointer(group,spot,binding))continue;
    const plane=(item.extension||item.sewn)?new T.Plane().setFromNormalAndCoplanarPoint(localCamera.getWorldDirection(vec()),hit.point):
      kit.dragPlane(localCamera,hit,item,sim);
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
        if(x&&h<545||!marked&&target==='hem'&&h>(label==='Studio jersey'?380:470))continue;
        ids.push(i*3);
      }
      if(ids.length){
        // Multiple pattern pieces can share a sensing line. Keep each
        // material address once, including the joined edge.
        if(marked){
          const prior=regions.find(r=>r.it===it&&r.target===target&&r.joint===joint);
          if(prior){
            prior.samples=[...new Set(prior.samples.concat(ids))];
            prior.points=prior.samples.map(()=>vec());
          }else regions.push({it,target,joint,y,x,side,samples:ids,points:ids.map(()=>vec())});
          continue;
        }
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
  const textiles=wardrobeSolver(sim,barrier);
  const pattern=textiles&&patternWear(sim);
  let startingPattern=false;
  if(textiles)sim.wardrobeTextiles=textiles;
  const separate=state=>kit.wardrobe[state.outfit]?.length>1&&kit.wardrobe[state.target]?.length>1;
  // Size a long open panel around both legs once when laying out the cut.
  // Only the free surface and contact reactions act after initialization.
  function placeOpenPanel({m,base},shape){
    const pelvis=sim.joints.Pelvis.getWorldPosition(vec()).applyMatrix4(sim.root.matrixWorld.clone().invert());
    const {width,rows,start}=shape;
    const p=new Float64Array(3*m.p.length),rest=new Float64Array(p.length),v=new Float64Array(p.length);
    for(let i=0;i<m.p.length;i++){
      m.p[i].clone().divideScalar(unit).toArray(p,3*i);base[i].clone().divideScalar(unit).toArray(rest,3*i);
    }
    const reverse=rest[start+1]>rest[start+3*(rows-1)*width+1];
    const index=(r,c)=>start+3*((reverse?rows-1-r:r)*width+c);
    supportOpenRows(sim,p,v,rest,index,rows,width,pelvis.y/unit,m.material.thickness/unit);
    const q=vec();
    for(let i=0;i<m.p.length;i++){
      q.fromArray(p,3*i).multiplyScalar(unit);
      m.prev[i].add(q).sub(m.p[i]);
      m.p[i].copy(q);
    }
  }
  function release(){
    if(grip)settleUntil=performance.now()+2200;
    grip=null;
    c.drop();
  }
  return {
    textileSurfaces:textiles?.surfaces,
    checkpoint(mesh){
      const itemIndex=it=>{
        const i=sim.list.indexOf(it);
        if(i<0)throw RangeError('Unknown native garment item');
        return i;
      };
      const seam=s=>s&&{...s,it:itemIndex(s.it)};
      return {outfit,changing,previous,settleUntil,previousTension,settling,startingPattern,goals,feedback,stance,
        grip:grip&&{...grip,attachment:grip.attachment&&{points:grip.attachment.points}},
        plan:plan&&{...plan,seam:seam(plan.seam)},
        measured:measured&&{offsets:measured.offsets,seams:[...measured.seams].map(([k,v])=>[k,seam(v)])},
        transit:[...transit].map(([it,v])=>[itemIndex(it),v]),
        textiles:textiles?.checkpoint(mesh),barrier:barrier?.checkpoint()};
    },
    restoreCheckpoint(row,installMesh,shift){
      if(row.outfit!==outfit||!!row.textiles!==!!textiles)throw RangeError('Garment selection changed');
      textiles?.restoreCheckpoint(row.textiles,installMesh);
      barrier?.restoreCheckpoint(row.barrier);
      ({changing,previous,settleUntil,previousTension,settling,startingPattern,goals,feedback,stance,grip,plan}=row);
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
    get firstInterval(){return startingPattern?1/240:undefined;},
    openPanelContact:barrier?{project:barrier.projectParticle,resolve:barrier.openPanel,restore:barrier.restorePanel}:null,
    upperPanel,
    layers(state,key){
      startingPattern=!!pattern&&textiles.pattern!==pattern&&selected(state,key);
      if(state.motor?.layer)return kit.wardrobe[key];
      if(state.action==='change'&&state.progress>=.55&&state.progress<.72&&separate(state)){
        return wardrobeMixedLayers(kit.wardrobe,state.target,state.outfit);
      }
      return kit.wardrobe[key];
    },
    get held(){return !!(grip&&c.pointer&&!textiles?.report?.rejected)},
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
      if(reset){
        barrier?.reset();release();transit.clear();measured=null;plan=null;settling=7;
        // Portrait loading already advanced the previous outfit's
        // clock. The incoming assembly has no velocity history yet.
        return this.firstInterval??1/30;
      }
      if(startingPattern)return this.firstInterval;
      if(!elapsed&&(grip||now<settleUntil))elapsed=wall;
      // Long render gaps must not turn gravity into a single large impulse.
      return T.MathUtils.clamp(elapsed,1/240,1/30);
    },
    prepare(state,key,t){
      if(textiles){
        const next=selected(state,key)?pattern:null;
        textiles.pattern?.restore();
        if(next!==textiles.pattern){
          if(textiles.pattern){textiles.pattern.release();textiles.resetInventory();}
          if(next){
            release();textiles.resetInventory();barrier.restore();
            textiles.leavePreviousLook?.();
          }
          textiles.pattern=next;
          measured=regions=plan=null;
        }
      }
      barrier?.restore();
      // The loose shorts rely on the casing alone for support. Give it
      // firmer hoop tension without pinning the garment to the pelvis.
      if(!textiles&&outfitSlots(outfit).bottom!==outfitSlots(key).bottom&&Number.isFinite(sim.weave?.tension)){
        if(outfitSlots(key).bottom==='Short'){
          previousTension=sim.weave.tension;
          sim.weave.tension=1.75;
        }else if(previousTension!==null){
          sim.weave.tension=previousTension;
          previousTension=null;
        }
      }
      if(outfit!==key||state.action==='change'){
        measured=null;regions=null;plan=null;
        // The loose trouser hems can start 6 cm above the ankle before
        // gravity seats them. Count actual solves, independent of frame rate.
        settling=7;
      }
      outfit=key;
      changing=state.action==='change';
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
        c.reaching=true;
        goals=dressingPose(kit,sim,state.motor);
        // Let the existing hand detector measure the articulated grasp.
        c.intent={L:null,R:null};
      }else gesture(kit,sim,state,t,plan);
    },
    finish(state,t,dt,readings,upperKey=outfit,lowerKey=upperKey,compute=false){
      if(!textiles&&outfitSlots(outfit).bottom==='Short'){
        const shorts=sim.weave?.stretch?.groups?.find(c=>c.key==='Shorts')?.g;
        if(shorts?.mat&&shorts!==tunedShorts){
          shorts.mat={...shorts.mat,mu:.75,band:.895};
          tunedShorts=shorts;
        }
      }
      if(compute&&barrier&&!textiles?.pattern)return barrier.prepareAsync().then(complete);
      barrier?.prepare();
      return complete();
      function complete(){
        const m=state.motor;
        if(textiles){
          const fit=state.wardrobeFitScales||{};
          const top=outfitIdentities(upperKey)?.top??upperKey;
          const bottom=outfitIdentities(lowerKey)?.bottom??lowerKey;
          const upper=fitDimensions(fit,upperKey,outfitIdentities(upperKey)).top;
          const lower=fitDimensions(fit,lowerKey,outfitIdentities(lowerKey)).bottom;
          const lining=looks.get(bottom)?.leg==='skirt'
            ?[lower[0],fitScales(fit,lowerKey,outfitIdentities(lowerKey)).bottom,lower[2]]:lower;
          if(textiles.pattern){
            const failed=error=>{pattern.reject(error);measured=null;feedback=null;transit.clear();throw error;};
            const finished=()=>{textiles.report=pattern.report;regions=null;};
            if(compute&&textiles.localPhysicalCandidate){
              return pattern.stepAsync({top:upper,bottom:lower},dt,state.execution?.cutOrigin,textiles.localPhysicalCandidate)
                .catch(failed).finally(finished).then(afterCloth);
            }
            try{pattern.step({top:upper,bottom:lower},dt,state.execution?.cutOrigin);}
            catch(error){failed(error);}finally{finished();}
          }else{
            textiles.step({identity:{top,bottom},panelAxes:lower,axes:{top:upper,bottom:lining},upper:upperPanel,topology:upperTubeTopology,outer:outerTubeTopology,placeOpenPanel,
              material:{top:wardrobeMaterial(upperKey,'top'),bottom:wardrobeMaterial(lowerKey,'bottom')},
              anchored:fit.bodyAnchoring!==false&&!m?.layer},dt,state);
            if(textiles.report?.rejected){
              measured=null;feedback=null;transit.clear();
              barrier?.(null,true,0);
              return;
            }
            // Keep native readbacks (authored lengths, index and dimensions)
            // available to existing controls, without a second integration.
            if(resizeFit(state,upperKey,lowerKey)){measured=null;regions=null;settling=7;}
          }
        }
        return afterCloth();
      }
      function afterCloth(){
        const m=state.motor;
        // A reach alone does not establish contact. Retain the solver's
        // matching hand and garment hit so a slower sensor can see it after
        // release, even if the foreground has advanced to a new action.
        if(plan?.overlay&&plan.seam&&!plan.gripped&&!plan.cancelled){
          const group=plan.seam.it.sewn?.m.id??solverGroup(kit,plan.seam.it,0,outfit);
          plan.gripped=['L','R'].some(side=>c.intent[side]!=null&&c.holds?.[side]?.id===group);
        }
        if(!textiles?.pattern)barrier?.(null,true,0);
        if(m?.layer)feedback=measureDressing(sim,m,goals,transit);
        else transit.clear();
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

// Feed back actual contact and displacement of the changing article.
// Motor waypoints remain hand goals. They never prescribe a cloth pose.
function measureDressing(sim,m,goals,transit){
  const hands=['L','R'].map(k=>sim.contact15.hands[k].pinch.clone().multiplyScalar(unit));
  const errors=goals.flatMap((g,i)=>g.clone().sub(hands[i]).toArray());
  const nearest=[Infinity,Infinity],touch=[vec(),vec()];
  let sum=0,count=0;
  const q=vec();
  for(const item of sim.list){
    if(!item.cloth||!item.o.visible||!item.freeWorld||upperPanel(item)===(m.layer==='lower'))continue;
    const p=item.o.geometry.attributes.position.array,prior=transit.get(item);
    for(let i=0;i<p.length;i+=3){
      q.fromArray(p,i);
      for(let j=0;j<2;j++){
        const d=q.distanceToSquared(hands[j]);
        if(d<nearest[j]){nearest[j]=d;touch[j].copy(q).sub(hands[j]);}
      }
      if(prior)for(let a=i;a<i+3;a++)sum+=(p[a]-prior[a])**2;
      count++;
    }
    transit.set(item,p.slice());
  }
  for(let j=0;j<2;j++)if(nearest[j]>.022**2)touch[j].toArray(errors,j*3);
  return {serial:m.serial,hands:goals.flatMap((g,i)=>g.clone().add(vec().fromArray(m.bias,i*3)).toArray()),
    error:errors,gap:count?Math.sqrt(Math.max(...nearest)):null,residual:count?Math.sqrt(sum/count):null};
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
  function relativeStart(from,to){
    if(!moving)return false;
    let best,score=Infinity;
    for(const a of arms){
      if(!a.active||from.x<a.x&&to.x<a.x||from.x>a.X&&to.x>a.X||
          from.y<a.y&&to.y<a.y||from.y>a.Y&&to.y>a.Y||
          from.z<a.z&&to.z<a.z||from.z>a.Z&&to.z>a.Z)continue;
      // A broad swept box also includes cloth the arm is moving away
      // from. Reject receding and tangential misses in the moving frame.
      const x=from.x-a.cx,y=from.y-a.cy,z=from.z-a.cz;
      const u=a.dx+from.x-to.x,v=a.dy+from.y-to.y,w=a.dz+from.z-to.z;
      const approach=x*u+y*v+z*w;
      if(approach<=0)continue;
      const t=Math.min(1,approach/(u*u+v*v+w*w));
      const d=(x-t*u)**2+(y-t*v)**2+(z-t*w)**2;
      if(d<a.r2&&d<score){best=a;score=d}
    }
    if(!best)return false;
    from.x+=best.dx;from.y+=best.dy;from.z+=best.dz;
    return true;
  }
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
  function sample(x,y,z){
    const i=Math.floor(x),j=Math.floor(y),k=Math.floor(z);
    if(i<0||i>=nx-1||j<0||j>=ny-1||k<0||k>=nz-1)return 0;
    const a=i+j*nx+k*slab,b=a+nx,c=a+slab,d=b+slab;
    const u=x-i,v=y-j,w=z-k;
    return (1-w)*((1-v)*((1-u)*field[a]+u*field[a+1])+v*((1-u)*field[b]+u*field[b+1]))+
      w*((1-v)*((1-u)*field[c]+u*field[c+1])+v*((1-u)*field[d]+u*field[d+1]));
  }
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
    // A render-space contact projection can amplify sub-millimetre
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
    for(const it of sim.list)if(it.cloth&&it.o.visible&&it.freeWorld&&it.o.geometry.index)resolve(it,transit,contactFit,dt);
  };
  solve.prepare=()=>{build();prepared=true};
  solve.prepareAsync=async()=>{await build(true);prepared=true};
  // Apply the same posed-skin contact correction to actual material nodes
  // before rendering. A previous exterior node supplies the continuous
  // collision side; no position is attached to a body point.
  const candidate=vec(),from=vec(),normal=vec(),original=vec(),intended=vec();
  solve.movingArms=()=>moving;
  // Actual immutable generation identity of the native sampled barrier.
  // The field is copied by the numerical encoder; no posed samples or
  // changed motion can reuse an earlier native generation.
  solve.deviceOccupancy=()=>valid?{
    revision:occupancyRevision,nx,ny,nz,unit,scale,ox,oy,oz,
    field:field.subarray(0,slab*nz),
    arms:moving?arms.filter(a=>a.active).map(a=>[a.dx,a.dy,a.dz,a.cx,a.cy,a.cz,a.r2,a.x,a.y,a.z,a.X,a.Y,a.Z]):[]
  }:null;

  solve.projectParticle=(p,i,delta,prior,relative=false,armsOnly=false)=>{
    const s=scale*unit,depth=v=>sample(v.x*s+ox,v.y*s+oy,v.z*s+oz);
    original.fromArray(p,i);candidate.copy(original).add(delta);intended.copy(candidate);from.fromArray(prior,i);normal.set(0,0,0);
    let arm=false;
    if(relative&&moving){
      from.multiplyScalar(unit);candidate.multiplyScalar(unit);
      arm=relativeStart(from,candidate);
      if(armsOnly&&!arm)return null;
      from.divideScalar(unit);candidate.copy(intended);
    }
    const entry=depth(from);
    if(arm&&entry>=.24&&entry<1.5)candidate.copy(from);
    else if(entry<.24&&from.distanceToSquared(candidate)>1e-6){
      // Analytic occupancy sweep in the same grid as the mesh oracle.
      solve.limit(from,candidate);
    }
    let touched=candidate.distanceToSquared(intended)>1e-8;
    for(let j=0;j<16;j++){
      const d=depth(candidate);if(d<=.20)break;
      const x=candidate.x*s+ox,y=candidate.y*s+oy,z=candidate.z*s+oz,h=d>1?Math.min(d,3):.92;
      normal.set(sample(x-h,y,z)-sample(x+h,y,z),sample(x,y-h,z)-sample(x,y+h,z),sample(x,y,z-h)-sample(x,y,z+h));
      if(normal.lengthSq()<1e-8)break;
      candidate.addScaledVector(normal.normalize(),Math.min(2,(d-.12)*1.05)/s);touched=true;
    }
    if(!touched)return null;
    delta.copy(candidate.sub(original));
    return normal.lengthSq()>.5?normal:null;
  };
  // Initial assembly only. Interpolate the displacement of the posed
  // surface at each reference vertex. A spatial grid avoids an all-pairs
  // search. No correspondence or body attachment survives this operation.
  let bindGrid;
  solve.place=m=>{
    // build() rasterizes xyz in place. The accepted packed geometry is
    // retained in metres in previous, also on a cache hit.
    const posed=previous;
    const pitch=.05;
    const key=(x,y,z)=>x+4096*(y+4096*z);
    if(!bindGrid){
      bindGrid=new Map();
      for(const {it,n,start} of pieces){
        const source=it.source??it.o.geometry.attributes.position.array;
        for(let i=0;i<n;i++){
          const a=source[3*i],b=source[3*i+1],c=source[3*i+2];
          const id=key(Math.floor(a/pitch),Math.floor(b/pitch),Math.floor(c/pitch));
          if(!bindGrid.has(id))bindGrid.set(id,[]);
          bindGrid.get(id).push({a,b,c,index:start+3*i});
        }
      }
    }
    for(let i=0;i<m.p.length;i++){
      const p=m.p[i];
      const x=Math.floor(p.x/pitch),y=Math.floor(p.y/pitch),z=Math.floor(p.z/pitch);
      let dx=0,dy=0,dz=0,sum=0;
      if(![x,y,z].every(Number.isSafeInteger))throw new FitGeometryError('Unrepresentable initial garment position');
      for(let a=-1;a<=1;a++)for(let b=-1;b<=1;b++)for(let c=-1;c<=1;c++){
        const bin=bindGrid.get(key(x+a,y+b,z+c));
        if(!bin)continue;
        for(const row of bin){
          const d=(p.x-row.a)**2+(p.y-row.b)**2+(p.z-row.c)**2;
          const weight=1/(d+.0001)**2,j=row.index;
          sum+=weight;
          dx+=weight*(posed[j]-row.a);dy+=weight*(posed[j+1]-row.b);dz+=weight*(posed[j+2]-row.c);
        }
      }
      if(sum){p.x+=dx/sum;p.y+=dy/sum;p.z+=dz/sum;}
      m.prev[i].copy(p);
    }
  };
  // Reject a pointer target at first entry, before any drag, stick or
  // warp constraints get to pull the pattern through to the opposite side.
  solve.limit=(from,to)=>{
    const s=scale*unit;
    if(!(s>0))return;
    const n=Math.ceil(2*s*from.distanceTo(to));
    if(!Number.isSafeInteger(n))throw new FitGeometryError('Skin sweep cannot resolve this displacement');
    let first=1,last=n;
    // Skin occupancy is identically zero outside this field. Clip long
    // sweeps to its slabs, retaining the original sample lattice and its
    // predecessor for first entry. A diverging trial must not scan metres
    // of empty space before it reaches the posed body.
    if(n>2*(nx+ny+nz)){
      for(let axis=0;axis<3;axis++){
        const offset=axis===0?ox:axis===1?oy:oz,extent=(axis===0?nx:axis===1?ny:nz)-1;
        const p=from.getComponent(axis)*s+offset,d=(to.getComponent(axis)-from.getComponent(axis))*s;
        if(!d){if(p<0||p>=extent)return;continue;}
        const a=(-p/d)*n,b=((extent-p)/d)*n;
        first=Math.max(first,Math.floor(Math.min(a,b))-1);
        last=Math.min(last,Math.ceil(Math.max(a,b))+1);
        if(first>last)return;
      }
    }
    for(let i=first;i<=last;i++){
      point.lerpVectors(from,to,i/n);
      if(sample(point.x*s+ox,point.y*s+oy,point.z*s+oz)<=.38)continue;
      to.lerpVectors(from,to,(i-1)/n);
      break;
    }
  };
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
    return {frame,valid,previous,prepared,results,nx,ny,nz,slab,ox,oy,oz,scale,
      field:valid?field.subarray(0,slab*nz):null};
  };
  solve.restoreCheckpoint=row=>{
    if(row.previous.length!==previous.length||row.valid&&row.field.length!==row.slab*row.nz)
      throw RangeError('Garment skin dimensions changed');
    solve.restore();
    ({frame,valid,prepared,nx,ny,nz,slab,ox,oy,oz,scale}=row);
    previous.set(row.previous);xyz.set(previous);
    if(valid)field=row.field;
    bindGrid=null;moving=false;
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

// Additional pattern pieces are enrolled exactly once per construction.
// The trim uses one duplicate seam column for UV continuity. Only actual
// material vertices are simulated, including both sides of the closure.
function sewnTube(tube,columns,rows,slot,base,posed,config,targets,paint){
  const id='wardrobe/'+config.identity[slot]+'/'+tube.mesh.name;
  const piece=authoredPiece(id,config.material[slot],base,ringPattern(columns,rows+1),posed);
  const edge=Array.from({length:columns},(_,i)=>i);
  piece.links=targets.length?sewEdge(piece.m,edge,targets):[];
  piece.support=edge.map(i=>({id,binding:{f:[i],w:[1]},goal:posed[i].clone(),stiffnessNPerM:850/edge.length}));
  piece.draw=()=>tube.draw((i,r,c,t,a,p,color)=>{
    const q=piece.m.p[r*columns+c];
    p.setXYZ(i,q.x,q.y,q.z);
    const ink=paint(r,c,a);
    color.setXYZ(i,ink.r,ink.g,ink.b);
  });
  piece.slot=slot;piece.identity=config.identity[slot];
  piece.item={id,o:tube.mesh,m:piece.m,columns,extension:true};
  return piece;
}

function skirtPanel(tube,lower,look,config,targets){
  const columns=72,rows=12;
  const rings=skirtBindings(lower,columns,rows),base=[];
  function sample(r,c,live=false){
    const {a,b,weight}=rings[r][c];
    if(live)return vec().fromBufferAttribute(a.position,a.index).lerp(vec().fromBufferAttribute(b.position,b.index),weight);
    return vec().set(a.x,a.y,a.z).lerp(vec().set(b.x,b.y,b.z),weight);
  }
  const shift=vec();
  for(let c=0;c<columns;c++)shift.add(sample(0,c,true)).sub(sample(0,c));
  shift.divideScalar(columns);
  for(let r=0;r<=rows;r++){
    const center=vec();
    for(let c=0;c<columns;c++)center.add(sample(r,c));
    center.divideScalar(columns);
    const t=r/rows;
    for(let c=0;c<columns;c++){
      const angle=c*2*Math.PI/columns,fold=.5+.5*Math.cos(angle*18);
      const q=sample(r,c).sub(center).multiplyScalar(1.045+t*(.17+fold*.10)).add(center);
      if(r===0)q.addScaledVector(sample(r,c).sub(sample(1,c)),.25);
      if(t>.5)q.addScaledVector(sample(r,c).sub(sample(0,c)),(t-.5)*.25);
      base.push(q);
    }
  }
  const main=new T.Color(look.colors[1]),trim=new T.Color(look.colors[2]),ink=new T.Color();
  return sewnTube(tube,columns,rows,'bottom',base,base.map(q=>q.clone().add(shift)),config,targets,(r,c,a)=>{
    const fold=.5+.5*Math.cos(a*18),check=look.pattern==='check'?.28*(Math.floor(c/3)%2+r%2):0;
    return ink.copy(main).lerp(trim,r===0||r===rows-1?.74:check).multiplyScalar(.91+.09*fold);
  });
}

// The cut uses arm length to grade the pattern and the current shoulder
// coordinate frame for initial assembly. Subsequent motion is transmitted
// through the fabric seam and physical contact with the articulating arm.
function teeSleeve(tube,joints,side,look,config,targets){
  const columns=32,rows=8,base=[];
  const start=vec().setFromMatrixPosition(joints['UpperArm'+side].matrixWorld);
  const axis=vec().setFromMatrixPosition(joints['Forearm'+side].matrixWorld).sub(start);
  const length=axis.length();
  axis.normalize();
  const front=vec().set(0,0,1).transformDirection(joints.Chest.matrixWorld);
  if(Math.abs(front.dot(axis))>.97)front.set(1,0,0).transformDirection(joints.Chest.matrixWorld);
  const across=vec().crossVectors(axis,front).normalize();
  front.crossVectors(across,axis).normalize();
  const main=new T.Color(look.colors[0]),trim=new T.Color(look.colors[2]);
  for(let r=0;r<=rows;r++)for(let c=0;c<columns;c++){
    const t=r/rows,a=c*2*Math.PI/columns;
    const radial=across.clone().multiplyScalar(Math.sin(a)).addScaledVector(front,Math.cos(a));
    const radius=length*(.28-.044*t)*smooth(-.09,.26,t);
    base.push(start.clone().addScaledVector(axis,(t*.74-.235)*length).addScaledVector(radial,radius));
  }
  return sewnTube(tube,columns,rows,'top',base,base,config,targets,r=>r===7?trim:main);
}

export function wardrobeFinish(model,list,joints,sim={}){
  const panels=list.filter(it=>it.cloth&&it.source);
  const styled=new Map(),dyes=new WeakMap();
  // Stable topology across wardrobe changes. Start the solver lazily.
  const tube=clothTube(model,'Pleated overskirt',72,12);
  const sleeves=['L','R'].map(side=>({side,tube:clothTube(model,'T-shirt sleeve '+side,32,8)}));
  let previous,skirt;
  function extensions(config,articles){
    const extra=[],upper=looks.get(config.identity.top),bottom=looks.get(config.identity.bottom);
    tube.mesh.visible=false;
    for(const s of sleeves)s.tube.mesh.visible=false;
    const targets=slot=>articles.filter(a=>a.slot===slot).map(a=>a.m);
    if(bottom?.leg==='skirt'){
      const lower=panels.filter(it=>it.o.visible&&['Shorts','Band','Lime'].includes(it.k));
      if(lower.length){
        const surfaces=targets('bottom');
        if(!skirt||skirt.identity!==config.identity.bottom||skirt.parent!==surfaces[0]){
          skirt=skirtPanel(tube,lower,bottom,config,surfaces);
          skirt.parent=surfaces[0];
        }
        skirt.axes=config.panelAxes;
        extra.push(skirt);
      }
    }
    if(upper?.cut==='tee'&&panels.some(it=>it.k==='Tee'&&it.o.visible)){
      const surfaces=targets('top');
      for(const s of sleeves){
        if(!s.piece||s.piece.identity!==config.identity.top||s.piece.parent!==surfaces[0]){
          s.piece=teeSleeve(s.tube,joints,s.side,upper,config,surfaces);
          s.piece.parent=surfaces[0];
        }
        s.piece.axes=config.axes.top;
        extra.push(s.piece);
      }
    }
    return extra;
  }
  if(sim.wardrobeTextiles){
    sim.wardrobeTextiles.extensions=extensions;
    sim.wardrobeTextiles.leavePreviousLook=()=>{
      // At an opt-in change only, release extensions belonging to the
      // outgoing look before the new material buffers take ownership.
      restore();previous=undefined;
      tube.mesh.visible=false;
      for(const s of sleeves)s.tube.mesh.visible=false;
    };
  }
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
    // Standalone pattern fixtures have a supplied, prescribed boundary
    // instead of a simulated liner. Advance them with the same shell solver.
    if(!sim.wardrobeTextiles){
      const identity={top:outfitIdentities(key)?.top??key,bottom:outfitIdentities(lowerKey)?.bottom??lowerKey};
      const axes=fitDimensions(state.wardrobeFitScales||{},lowerKey,outfitIdentities(lowerKey));
      const material={top:wardrobeMaterial(key,'top'),bottom:wardrobeMaterial(lowerKey,'bottom')};
      const pieces=extensions({identity,axes,panelAxes:axes.bottom,material},[]);
      const skin=contact&&skinObstacle({projectParticle:contact.project});
      for(const piece of pieces){
        fitPiece(piece,piece.axes,skin?.project);
        if(skin)projectSkin(piece.m,skin);
      }
      if(pieces.length&&dt>0)stepCloth(pieces.map(a=>a.m),skin?[skin]:[],[],pieces.flatMap(a=>a.support),{dt,trace:sim.trace,preferIterations:true});
      for(const piece of pieces)piece.draw();
    }
  };
}

// Scale the native cloth solver's material/rest configuration, never the
// avatar transform or final rendered vertices. Constraints retain stiffness,
// seams, particle mass, collision thickness and contact topology.
const fitUnit=.0024;
export {FitGeometryError};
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
