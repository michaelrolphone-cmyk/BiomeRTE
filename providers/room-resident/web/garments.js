import * as T from 'three';

const unit=.0024; // metres per Silk contact-space unit
const vec=(...args)=>new T.Vector3(...args);
const smooth=(a,b,t)=>T.MathUtils.smoothstep(t,a,b);
const on=(a,b,c,d,t)=>smooth(a,b,t)*(1-smooth(c,d,t));

const laceScale=1/3, seamV=.11;

// Extend the lace onto adjacent skin. Retain the skin weights and the
// solver's final positions so the real surface shows through each opening.
function edging(parent,material,name,coordinates,end){
  const source=parent.geometry,idx=source.index.array;
  const ids=[],uv=[],triangles=[],remap=new Map();
  const at=i=>{
    if(!remap.has(i)){
      remap.set(i,ids.length);
      ids.push(i);
      // Repeat smaller scallops along the edge at the same aspect ratio.
      uv.push(coordinates[2*i]/laceScale,T.MathUtils.clamp(seamV+.87*coordinates[2*i+1],.002,.997));
    }
    return remap.get(i);
  };
  for(let j=0;j<end;j+=3){
    const a=idx[j],b=idx[j+1],c=idx[j+2];
    if(2*Math.max(a,b,c)>=coordinates.length||
       Math.max(coordinates[a*2+1],coordinates[b*2+1],coordinates[c*2+1])<-.1)continue;
    if(Math.min(coordinates[a*2+1],coordinates[b*2+1],coordinates[c*2+1])>1)continue;
    triangles.push(at(a),at(b),at(c));
  }
  if(!triangles.length)return;
  const g=new T.BufferGeometry();
  g.setIndex(triangles);
  g.setAttribute('uv',new T.Float32BufferAttribute(uv,2));
  const positions=new T.Float32BufferAttribute(new Float32Array(ids.length*3),3).setUsage(T.DynamicDrawUsage);
  const normals=new T.Float32BufferAttribute(new Float32Array(ids.length*3),3).setUsage(T.DynamicDrawUsage);
  g.setAttribute('position',positions);g.setAttribute('normal',normals);
  // The upper legs also have shape keys driven by knee flexion.
  g.morphTargetsRelative=source.morphTargetsRelative;
  for(const k of ['position','normal']){
    if(source.morphAttributes[k])g.morphAttributes[k]=source.morphAttributes[k].map(from=>{
      const to=new T.Float32BufferAttribute(new Float32Array(ids.length*3),3);
      ids.forEach((id,i)=>to.setXYZ(i,from.getX(id),from.getY(id),from.getZ(id)));
      return to;
    });
  }
  const lace=parent.isSkinnedMesh?new T.SkinnedMesh(g,material):new T.Mesh(g,material);
  if(parent.morphTargetInfluences)lace.morphTargetInfluences=parent.morphTargetInfluences;
  if(parent.isSkinnedMesh){
    for(const k of ['skinIndex','skinWeight']){
      const from=source.attributes[k],to=k==='skinIndex'?
        new T.Uint16BufferAttribute(new Uint16Array(ids.length*4),4):
        new T.Float32BufferAttribute(new Float32Array(ids.length*4),4);
      ids.forEach((id,i)=>to.setXYZW(i,from.getX(id),from.getY(id),from.getZ(id),from.getW(id)));
      g.setAttribute(k,to);
    }
    lace.bindMode=parent.bindMode;
    lace.bind(parent.skeleton,parent.bindMatrix);
  }
  lace.name=name;
  lace.userData.system='Lace';
  lace.frustumCulled=false;
  lace.castShadow=lace.receiveShadow=true;
  lace.raycast=()=>{};
  parent.add(lace);
  const {position,normal}=source.attributes;
  const p=vec(),n=vec();
  function follow(){
    for(let i=0;i<ids.length;i++){
      n.fromBufferAttribute(normal,ids[i]).normalize();
      p.fromBufferAttribute(position,ids[i]).addScaledVector(n,.00065);
      positions.setXYZ(i,p.x,p.y,p.z);
      normals.setXYZ(i,n.x,n.y,n.z);
    }
    positions.needsUpdate=normals.needsUpdate=true;
  }
  follow();
  return follow;
}

function fitLace(list,foundation,labels){
  const g=foundation.geometry,{position:p,bindingSeam}=g.attributes;
  const surface=list.find(it=>it.k==='Surface'&&it.labels?.[0]?.[0]==='Midriff')?.o;
  const legs=['L','R'].map(side=>list.find(it=>it.k==='Covered'+side)?.o);
  // Older kits have different skin loops. Leave their solid base intact.
  if(!bindingSeam||labels?.[0]?.[0]!=='Torso foundation'||labels[0][2]!==65*85||
      p.count!==10009||surface?.geometry.attributes.position.count!==17680||
      legs.some(o=>o?.geometry.attributes.position.count!==1600))return;
  const loops=Array.from({length:84},()=>[]);
  for(let i=0;i<5525;i++)if(bindingSeam.getX(i))loops[i%85%84].push(p.getY(i));
  if(loops.some(row=>!row.length))return;
  const heights=loops.map(ys=>[Math.min(...ys),Math.max(...ys)]);
  const curve=heights.map(([lo,hi],i)=>{
    const l=heights[(i+83)%84],r=heights[(i+1)%84];
    return [(l[0]+2*lo+r[0])/4,(l[1]+2*hi+r[1])/4];
  });
  const torso=new Float32Array(5525*2);
  for(let i=0;i<5525;i++){
    const col=i%85,[lo,hi]=curve[col%84],y=p.getY(i);
    torso[2*i]=16*col/84;
    const distance=Math.max(lo-y,y-hi)+.00055;
    torso[2*i+1]=distance/.027;
  }
  const material=new T.MeshStandardMaterial({name:'Ivory openwork lace',side:T.DoubleSide,
    alphaTest:.28,roughness:.78});
  if(typeof document!=='undefined'){
    const tile=new T.CanvasTexture(laceTile(document.createElement('canvas')));
    tile.name='Lace thread and open mesh';tile.wrapS=T.RepeatWrapping;
    tile.flipY=false;tile.colorSpace=T.SRGBColorSpace;tile.anisotropy=4;
    material.map=tile;material.bumpMap=tile;material.bumpScale=.00028;
  }else material.visible=false;
  const bands=[edging(foundation,material,'Neckline and underband',torso,g.index.count)];
  for(const parent of [surface,...legs]){
    const leg=parent!==surface,width=leg?80:85;
    const geo=parent.geometry,pos=geo.attributes.position;
    const uv=new Float32Array(pos.count*2);
    for(let i=0;i<pos.count;i++){
      const col=i%width;
      // Mirror at the closed leg seam. The waist has a duplicate back column.
      uv[i*2]=leg?10*Math.min(col,80-col)/80:18*col/84;
      uv[i*2+1]=leg?(pos.getY(1520+col)-pos.getY(i))/.026:(pos.getY(i)-pos.getY(col))/.029;
    }
    bands.push(edging(parent,material,leg?parent.name+' leg opening':'Waist',uv,leg?geo.index.count:17304*3));
  }
  return ()=>{for(const follow of bands)follow?.()};
}

// Transparent between the twisted cords, picots, eyelets and net threads.
// The same alpha-tested texture is exported by the photo and video studio.
export function laceTile(canvas){
  // Narrow the motif around the seam inside the texture. Shrinking the
  // clamped vertex UV range instead would stretch it across coarse rows.
  // Transparent padding keeps full thread detail in both renderers.
  canvas.width=512;
  canvas.height=Math.round(canvas.width/laceScale);
  const ctx=canvas.getContext('2d');
  ctx.clearRect(0,0,canvas.width,canvas.height);
  ctx.translate(0,seamV*(canvas.height-canvas.width)+31);
  ctx.scale(1,1.12);
  ctx.lineJoin=ctx.lineCap='round';
  const ink='#dfcbb8',thread='#fffdf5';
  function cord(width,color,highlight=0){
    ctx.lineWidth=width;ctx.strokeStyle=color;ctx.stroke();
    if(highlight){ctx.lineWidth=highlight;ctx.strokeStyle=thread;ctx.stroke()}
  }
  function loop(x,y,rx,ry,angle=0){
    ctx.beginPath();ctx.ellipse(x,y,rx,ry,angle,0,2*Math.PI);
  }
  function arch(y){
    ctx.beginPath();ctx.moveTo(0,y);ctx.bezierCurveTo(64,y+222,448,y+222,512,y);
  }
  ctx.save();
  arch(163);ctx.lineTo(512,0);ctx.lineTo(0,0);ctx.closePath();ctx.clip();
  ctx.beginPath();
  for(let x=-512;x<=1024;x+=64){
    ctx.moveTo(x,0);ctx.lineTo(x+320,400);ctx.moveTo(x,0);ctx.lineTo(x-320,400);
  }
  cord(6,'#fff9ee');
  ctx.restore();
  arch(127);cord(12,ink,6);
  arch(163);cord(18,ink,9);
  for(let i=0;i<19;i++){
    const t=(i+.5)/19,u=1-t;
    const x=3*u*u*t*64+3*u*t*t*448+512*t*t*t,y=163+666*u*t;
    loop(x,y+12,9,15,Math.atan2(666*(1-2*t),192+1920*u*t));
    cord(8,ink,4);
  }
  for(const x of [0,512]){
    loop(x,95,54,47);cord(17,ink,9);
    loop(x,95,24,21);cord(12,ink,5);
  }
  for(const side of [-1,1]){
    loop(256+side*138,137,54,21,side*-.72);cord(14,ink,7);
    loop(256+side*110,208,37,14,-side*.59);cord(11,ink,5);
  }
  for(let i=0;i<8;i++){
    const a=i*Math.PI/4;
    loop(256+55*Math.cos(a),161+55*Math.sin(a),44,18,a);
    cord(16,ink,9);
  }
  loop(256,161,22,22);ctx.fillStyle=thread;ctx.fill();cord(9,ink);
  ctx.beginPath();ctx.moveTo(0,21);ctx.lineTo(512,21);cord(60,ink,40);
  ctx.setLineDash([13,7]);cord(5,ink);ctx.setLineDash([]);
  return canvas;
}

export function prepareLining(kit,list){
  if(!kit.applyLining)return;
  kit.applyLining(list);
  for(const {o,k,labels} of list){
    if(k!=='Foundation')continue;
    const g=o.geometry;
    kit.splitBase(g);
    // The topology shares boundary vertices. Keep the two materials separate
    // so the rim samples the skin while the textile has its own fixed dye.
    g.setAttribute('color',g.attributes.edgeSample);
    const rim=o.material,base=rim.clone();
    for(const m of [rim,base]){
      m.transparent=false;m.opacity=1;m.alphaTest=0;m.side=T.DoubleSide;
      m.map=null;
    }
    rim.name='Shoulder and waist';rim.color.set(0xffffff);rim.vertexColors=true;rim.roughness=.69;
    base.name='Ivory jersey';base.color.set(kit.jersey);base.vertexColors=false;base.roughness=.81;
    o.material=[rim,base];
    return fitLace(list,o,labels);
  }
}

function solverGroup(kit,item,triangle,outfit){
  if(item.k==='Band')return outfit==='Short'?'fittedShorts':'pants';
  if(item.k==='Cargo'){
    for(const [name,count] of item.labels){
      if(triangle<count)return /sock/i.test(name)?'socks':'pants';
      triangle-=count;
    }
  }
  return kit.groupFor(item,outfit);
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
  if(outfit==='Blush')rays.push([0,6],[0,-6],[6,0],[-6,0]);
  let cuff;
  for(const [dx,dy] of rays){
    ray.setFromCamera({x:x+px*dx,y:y+py*dy},camera);
    const hit=ray.intersectObjects(shapes,false)[0];
    if(!hit)continue;
    const item=active.get(hit.object);
    const offset=Math.max(Math.abs(dx),Math.abs(dy));
    if(offset>radius&&!item.id.startsWith('Pullover_Arm'))continue;
    if(offset>6&&(item!==cuff||!cuffSide(item,hit.faceIndex)))continue;
    const blocker=ray.intersectObjects(blocked,false)[0];
    if(blocker&&blocker.distance+.004<hit.distance){
      // A wrist can fill the projected opening. Search the visible rim
      // within a fingertip only when this cuff's own hand covers its center.
      // Every extra sample must pass the same depth and binding checks.
      if(!offset&&outfit==='Blush'){
        const side=cuffSide(item,hit.faceIndex);
        if(side&&blocker.object.name==='Surface_Hand'+side){
          cuff=item;
          rays.push([8,0],[-8,0],[0,8],[0,-8]);
        }
      }
      continue;
    }
    const group=solverGroup(kit,item,hit.faceIndex,outfit);
    hit.point.applyMatrix4(inverse);
    // The newer material mapping resolves a barycentric triangle sample
    // back to one pattern and region, even on overlapping folds. The grip
    // must already be active when the leg solver chooses its drag plane.
    const binding=kit.materialPoint?.(sim,item,group,hit);
    if(kit.materialPoint&&!binding)continue;
    const spot=hit.point.clone().divideScalar(unit);
    if(!sim.contact15.setPointer(group,spot,binding))continue;
    const plane=kit.dragPlane(localCamera,hit,item,sim);
    ray.setFromCamera({x,y},camera);
    const origin=ray.ray.applyMatrix4(inverse).intersectPlane(plane,vec());
    if(origin)return {id,plane,origin,spot};
    sim.contact15.drop();
  }
}

// Solve a two-segment reach with the current limb lengths. A pinch target
// places the fingers, never a reserved vertex on the garment. Capture and
// slippage remain entirely with the cloth contact solver.
function reach(joints,side,target,pole,direction,amount,grip){
  const sign=side==='L'?1:-1;
  const upper=joints['UpperArm'+side],fore=joints['Forearm'+side],hand=joints['Hand'+side];
  const start=upper.getWorldPosition(vec()),a=fore.position.length(),b=hand.position.length();
  const aim=new T.Quaternion().setFromUnitVectors(vec(0,-1,0),direction.normalize());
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
  const ref=neutral[outfit],regions=[];
  if(!ref)return regions;
  for(const it of sim.list){
    const {source,labels}=it;
    if(!it.cloth||!pieces.includes(it.k)||!source||!labels)continue;
    let start=0;
    for(const [label,,count] of labels){
      const first=start;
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
      for(let i=first;i<start;i++){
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
  const shorts=target==='waist'&&state.outfit==='Short';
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
    reach(j,hand,goal,pole,direction,weight,grip);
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

export function garmentControls(kit,sim){
  const c=sim.contact15;
  if(!c||!kit.dragPlane)return null;
  let grip=null,outfit='',changing=false,previous=0,settleUntil=0;
  let previousTension=null,tunedShorts=null;
  let measured=null,plan=null,regions=null,settling=0;
  const transit=new Map();
  const fittedPants=new WeakSet();
  const separate=state=>kit.wardrobe[state.outfit]?.length>1&&kit.wardrobe[state.target]?.length>1;
  function release(){
    if(grip)settleUntil=performance.now()+2200;
    grip=null;
    c.drop();
  }
  return {
    layers(state,key){
      if(state.action==='change'&&state.progress>=.55&&state.progress<.72&&separate(state)){
        return [kit.wardrobe[state.target][0],...kit.wardrobe[state.outfit].slice(1)];
      }
      return kit.wardrobe[key];
    },
    get held(){return !!(grip&&c.pointer)},
    fit(){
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
      c.pointer.cursor.copy(q.sub(grip.origin).divideScalar(unit).add(grip.spot));
      return true;
    },
    stepTime(elapsed,reset){
      const now=performance.now(),wall=(now-previous)*.001;
      previous=now;
      if(reset){release();transit.clear();measured=null;plan=null;settling=7;return 1/30}
      if(!elapsed&&(grip||now<settleUntil))elapsed=wall;
      // Long render gaps must not turn gravity into a single large impulse.
      return T.MathUtils.clamp(elapsed,1/240,1/30);
    },
    prepare(state,key,t){
      // The loose shorts rely on the casing alone for support. Give it
      // firmer hoop tension without pinning the garment to the pelvis.
      if(outfit!==key&&Number.isFinite(sim.weave?.tension)){
        if(key==='Short'){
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
      gesture(kit,sim,state,t,plan);
    },
    finish(state,t,dt){
      // A reach alone does not establish contact. Retain the solver's
      // matching hand and garment hit so a slower sensor can see it after
      // release, even if the foreground has advanced to a new action.
      if(plan?.overlay&&plan.seam&&!plan.gripped&&!plan.cancelled){
        const group=solverGroup(kit,plan.seam.it,0,outfit);
        plan.gripped=['L','R'].some(side=>c.intent[side]!=null&&c.holds?.[side]?.id===group);
      }
      const pattern=sim.weave?.pants?.current;
      if(pattern&&!fittedPants.has(pattern)){
        supportTrouserDrape(pattern);
        fittedPants.add(pattern);
      }
      // Silk assembles a garment lazily on its first solve. Fit the elastic
      // return and dry friction to this pair without changing the shared
      // fabric table, its current vertices or the user's grip.
      if(outfit==='Short'){
        const shorts=sim.weave?.stretch?.groups?.find(c=>c.key==='Shorts')?.g;
        if(shorts?.mat&&shorts!==tunedShorts){
          shorts.mat={...shorts.mat,mu:.75,band:.895};
          tunedShorts=shorts;
        }
      }
      if(changing&&state.target!==state.outfit)
        transfer(kit,sim,transit,state,t,dt,separate(state));
      else transit.clear();
      if(!changing&&kit.wardrobe[outfit]){
        regions??=seamMap(sim,outfit,kit.wardrobe[outfit]);
        measured=measure(sim,regions);
        if(settling)settling--;
      }
    }
  };
}

// During a handoff a garment is between its hanging shape and its fitted
// collision shell. Integrate the free panels with grip tension, gravity and
// velocity damping. Follow the native solution as the fabric is released.
// The native pattern, UVs and hand-contact particles stay in their own solver.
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
