import * as T from 'three';

const unit=.0024; // metres per Silk contact-space unit
const vec=(...args)=>new T.Vector3(...args);
const smooth=(a,b,t)=>T.MathUtils.smoothstep(t,a,b);
const on=(a,b,c,d,t)=>smooth(a,b,t)*(1-smooth(c,d,t));

export function prepareLining(kit,list){
  if(!kit.applyLining)return;
  kit.applyLining(list);
  for(const {o,k} of list){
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
    base.onBeforeCompile=shader=>{
      shader.vertexShader='attribute float bindingSeam; varying float edge;\n'+shader.vertexShader
        .replace('#include <begin_vertex>','#include <begin_vertex>\n edge=bindingSeam;');
      shader.fragmentShader='varying float edge;\n'+shader.fragmentShader
        .replace('#include <color_fragment>','#include <color_fragment>\n diffuseColor.rgb*=1.-.13*edge+.04*sin(edge*16.)*edge;');
    };
    o.material=[rim,base];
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
  for(const [dx,dy] of rays){
    ray.setFromCamera({x:x+px*dx,y:y+py*dy},camera);
    const hit=ray.intersectObjects(shapes,false)[0];
    if(!hit)continue;
    const item=active.get(hit.object);
    if(Math.max(Math.abs(dx),Math.abs(dy))>radius&&!item.id.startsWith('Pullover_Arm'))continue;
    const blocker=ray.intersectObjects(blocked,false)[0];
    if(blocker&&blocker.distance+.004<hit.distance)continue;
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

function gesture(kit,sim,state,t){
  const c=sim.contact15;
  c.intent={L:null,R:null};
  c.reaching=state.action==='adjust'||state.action==='change';
  if(!c.reaching||state.phoneHeld)return;
  const {action,target}=state;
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

export function garmentControls(kit,sim){
  const c=sim.contact15;
  if(!c||!kit.dragPlane)return null;
  let grip=null,outfit='',changing=false,previous=0,settleUntil=0;
  const transit=new Map();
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
      if(reset){release();transit.clear();return 1/30}
      if(!elapsed&&(grip||now<settleUntil))elapsed=wall;
      return T.MathUtils.clamp(elapsed,1/240,1/15);
    },
    prepare(state,key,t){
      outfit=key;
      changing=state.action==='change';
      if(changing||grip&&!c.pointer)release();
      gesture(kit,sim,state,t);
    },
    finish(state,t,dt){
      if(changing&&state.target!==state.outfit)
        transfer(kit,sim,transit,state,t,dt,separate(state));
      else transit.clear();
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
