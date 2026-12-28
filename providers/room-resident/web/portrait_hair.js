import * as T from 'three';
import palette from './hair_pigment.json' with {type:'json'};
import {toolFrame,contactParticle} from './tool_contact.js';
import {poseStamp,sweepBreak} from './room_fabric.js';

// Source pigment is a scene-linear authored value, not a display pixel. Keep
// the original COLOR_0 and pigment24 buffers intact for frame-packet custody;
// only the live shader receives the selected optical-density response. Cycles
// reads the same versioned palette and independently shades the original buffer.
export function pigmentLinear(color){
  const result=new Float32Array(color.count*3);
  for(let i=0,j=0;i<color.count;i++){
    result[j++]=color.getX(i);result[j++]=color.getY(i);result[j++]=color.getZ(i);
  }
  return result;
}
export async function pigmentFingerprint(values){
  const bytes=new Uint8Array(await globalThis.crypto.subtle.digest('SHA-256',values));
  return Array.from(bytes,b=>b.toString(16).padStart(2,'0')).join('');
}
export function calibratedPigment(values,density,ranges){
  const result=values.slice();
  for(let i=0;i<result.length;i++)result[i]=Math.pow(result[i],density[i%3]);
  for(const [start,end] of ranges)result.set(values.subarray(start*3,end*3),start*3);
  return result;
}
function bindPigmentShader(mesh,linear,density,ranges){
  const geometry=mesh.geometry,attribute=new T.Float32BufferAttribute(calibratedPigment(linear,density,ranges),3);
  geometry.setAttribute('roomHairPigment',attribute);
  const materials=Array.isArray(mesh.material)?mesh.material:[mesh.material];
  for(const mat of materials){
    if(!mat.vertexColors)continue;
    const compile=mat.onBeforeCompile,key=mat.customProgramCacheKey();
    mat.customProgramCacheKey=()=>key+'-hair-palette-'+palette.profile;
    mat.onBeforeCompile=function(shader,renderer){
      compile?.call(this,shader,renderer);
      // The old viewport-only dark-hair highlight compression and sepia
      // multiplier were tuned for the uncalibrated dark pigment. For the
      // enrolled pale dye, relax the old compression while retaining highlight detail, root shading
      // and individual lowlights to the actual optical renderer.
      shader.fragmentShader=shader.fragmentShader
        .replace('vec3 warm=vec3(.99,.89,.80);','vec3 warm=vec3(1.);')
        .replace('strand/=1.+1.02*max(0.,peak-.18);','strand/=1.+.32*max(0.,peak-.18);');
      shader.vertexShader='attribute vec3 roomHairPigment;\n'+shader.vertexShader.replace(
        '#include <color_vertex>',`#include <color_vertex>
        #if defined(USE_COLOR_ALPHA) || defined(USE_COLOR)
          vColor.rgb=roomHairPigment;
        #endif`);
    };
    mat.needsUpdate=true;
  }
}
// Match the exact known authored pigment fields, including alternate hair
// styles and the separately generated crown detail. A different palette or
// avatar is untouched. No global exposure or forced shade.
export async function prepareHairPigment(model,list,profile=palette.profile){
  if(profile!==palette.profile)return;
  const meshes=new Map(list.filter(part=>part.k.startsWith('Hair')).map(part=>[part.o,part.k]));
  model.traverse(o=>{if(o.isMesh&&o.name==='Crown detail'&&o.parent?.name==='Expression')meshes.set(o,'HairCommon')});
  const bySystem=new Map();
  for(const [mesh,system] of meshes){
    const color=mesh.geometry?.attributes.color;
    if(!color)continue;
    const linear=pigmentLinear(color),record=palette.materials[await pigmentFingerprint(linear)];
    if(!record||record.system!==system)continue;
    bindPigmentShader(mesh,linear,palette.density,record.accessories);
    bySystem.set(system,palette.density);
  }
  // The dense draw uses the same raw pigment24 as native curves. Alter its
  // shader evaluation, never the captured buffer, so there is no second dye.
  model.traverse(o=>{
    if(!o.geometry?.attributes.pigment24)return;
    const system=/^Silk fibres · (HairCommon|HairLoose|HairBraid)$/.exec(o.name)?.[1];
    const density=bySystem.get(system);if(!density)return;
    const mat=o.material;
    mat.uniforms.roomHairPigmentDensity={value:new T.Vector3(...density)};
    mat.vertexShader='uniform vec3 roomHairPigmentDensity;\n'+mat.vertexShader.replace(
      /\bpigment24\.rgb\b/g,'pow(pigment24.rgb,roomHairPigmentDensity)');
    mat.fragmentShader=mat.fragmentShader.replace('roomHairTint*vec3(.93,.85,.76)','roomHairTint');
    mat.needsUpdate=true;
  });
}

// Sample the solved ribbons that guide the rendered strands. Ignore the
// crown and express the drape below each shoulder in her own torso frame.
export function measureHair(list,{Chest,UpperArmL,UpperArmR},style){
  if(!Chest||!UpperArmL||!UpperArmR||!['HairLoose','HairBraid'].includes(style))return null;
  const mesh=list.find(it=>it.k===style&&it.o.visible)?.o;
  const count=mesh?.geometry.attributes.position?.count;
  if(!count)return null;
  const local=Chest.matrixWorld.clone().invert();
  const shoulder=bone=>new T.Vector3().setFromMatrixPosition(bone.matrixWorld).applyMatrix4(local);
  const left=shoulder(UpperArmL),right=shoulder(UpperArmR);
  if(!Number.isFinite(left.lengthSq()+right.lengthSq()))return null;
  const middle=(left.x+right.x)*.5,p=new T.Vector3();
  const samples=Math.min(1024,count),zones=[0,0,0,0];
  local.multiply(mesh.matrixWorld);
  let total=0;
  for(let i=0;i<samples;i++){
    mesh.getVertexPosition(Math.floor((i+.5)*count/samples),p).applyMatrix4(local);
    if(!Number.isFinite(p.x+p.y+p.z))return null;
    const onLeft=p.x>=middle,side=onLeft?left:right;
    if(p.y>side.y)continue;
    zones[(onLeft?0:1)+(p.z>=side.z?0:2)]++;
    total++;
  }
  if(!total)return null;
  // Round cumulative shares so the four percentages always add up to 100.
  let n=0,prior=0;
  const [leftFront,rightFront,leftBack,rightBack]=zones.map(size=>{
    n+=size;
    const end=Math.round(n*100/total),share=end-prior;
    prior=end;
    return share;
  });
  return {style,leftFront,rightFront,leftBack,rightBack};
}

// Older Portrait and Silk kits own their hair setup. Only the newer private
// runtime supplies both the ribbon material and the live fibre generator.
export function preparePortraitHair(kit,model,list,face){
  // The authored ribbon optics are independent of the optional dense fibre
  // display pass. Source/owner view may omit that pass without losing hair light.
  if(!kit.hairLight||!face?.root||!list.some(part=>part.k.startsWith('Hair')))return;

  const fromWorld={value:new T.Matrix4()},fromModel={value:new T.Matrix4()};
  const light={value:new T.Vector3()},tint={value:new T.Color()};
  const aim=new T.Vector3(),direct=new T.Color(),head=face.root;
  for(const part of list)if(part.k.startsWith('Hair')){
    part.col=part.o.material;
    kit.hairLight(part,fromWorld,light);
    // Frozen film exporter can record the existing authored optical response
    // separately from linear vertex pigment, without copying display tint.
    if(kit.hairLight.toString().includes('lockFalloff24')&&kit.hairLight.toString().includes('tint24'))
      part.o.geometry.userData.roomFibreOptics={profile:'strand-response-v1',headInverse:fromWorld.value,localLight:light.value};
    // Pigment varies along, as well as across, the guide. Bound the
    // directional boost on glancing locks so a folded strip cannot turn
    // into a solid gold band. Keep the broader cylindrical lobe.
    const material=part.col,compile=material.onBeforeCompile;
    if(compile){
      const key=material.customProgramCacheKey();
      material.customProgramCacheKey=()=>key+'-drape31';
      material.onBeforeCompile=function(shader,renderer){
        compile.call(this,shader,renderer);
        if(!shader.fragmentShader.includes('vStrandLine'))return;
        shader.fragmentShader=shader.fragmentShader.replace('#include <opaque_fragment>',`
          float rootFade=smoothstep(.018,.35,vFibreCoord.y);
          float lowlight=sin(.132*vStrandLine.w+1.52*vFibreCoord.y);
          float shafts=.976+.094*lowlight+.036*sin(2.13*vStrandLine.w+4.1*vFibreCoord.y);
          vec3 warm=vec3(.99,.89,.80);
          vec3 strand=outgoingLight*warm*shafts*mix(.91,1.,rootFade);
          float peak=max(strand.r,max(strand.g,strand.b));
          strand/=1.+1.02*max(0.,peak-.18);
          strand+=vec3(.025,.013,.008)*smoothstep(.0,.049,peak)*(1.-smoothstep(.03,.22,peak));
          outgoingLight=mix(outgoingLight,strand,step(.5,vStrandLine.w));
          #include <opaque_fragment>`);
      };
    }
  }

  // The standalone player writes world positions. Room solves in the
  // character's local frame, then positions that frame in the bedroom.
  // Keep the atlas local for camera changes and offline capture.
  const fibres=new T.Group();
  fibres.name='Portrait hair detail';
  model.add(fibres);
  const update=kit.surfaceFibres?kit.surfaceFibres(list,fibres,fromModel,light):()=>{};
  for(const mesh of fibres.children){
    const mat=mesh.material;
    mat.vertexShader=mat.vertexShader.replace(/\bviewMatrix\b/g,'modelViewMatrix');
    // Vary the free ends, retaining the same atlas lookup, root and
    // strand identity through pose changes. Keep the fine flyaways sparse.
    mat.vertexShader=mat.vertexShader.replace('float height24=',`bend+=smoothstep(.18,.7,t)*(.42*sin(28.*t+2.*phase)+.16*cos(42.*t+phase));
    float height24=`).replace('float excess=',`height24*=1.+.29*smoothstep(.24,.82,t);
    float excess=`);
    mat.uniforms.roomHairTint=tint;
    mat.fragmentShader='uniform vec3 roomHairTint;\n'+mat.fragmentShader.replace(
      '#include <colorspace_fragment>',
      'gl_FragColor.rgb*=roomHairTint*vec3(.93,.85,.76);gl_FragColor.a*=.82;\n#include <tonemapping_fragment>\n#include <colorspace_fragment>');
    // The float atlas is a uniform, not one of the material map slots
    // visited by releaseSkin. A cast swap must release its GPU allocation.
    const atlas=mat.uniforms.atlas24.value;
    mat.addEventListener('dispose',()=>atlas.dispose());
  }

  let windowLight,ambient,scene;
  return ()=>{
    // The model is only attached to Locomotion after the kit has loaded.
    if(!scene){
      scene=model;
      while(scene.parent)scene=scene.parent;
      scene.traverse(o=>{
        if(o.isDirectionalLight&&o.name==='window')windowLight=o;
        if(o.isHemisphereLight)ambient=o;
      });
    }
    fromModel.value.copy(head.matrix).invert();
    fromWorld.value.multiplyMatrices(model.matrixWorld,head.matrix).invert();
    if(windowLight){
      windowLight.getWorldPosition(light.value);
      light.value.sub(windowLight.target.getWorldPosition(aim));
    }else light.value.set(-1,1,1);
    light.value.transformDirection(fromWorld.value);

    // The strand pass is a ShaderMaterial. Follow the daylight controls
    // used by the room's standard materials, including a dark bedroom.
    if(windowLight&&ambient){
      tint.value.copy(ambient.color).multiplyScalar(.4*ambient.intensity)
        .add(direct.copy(windowLight.color).multiplyScalar(.18*windowLight.intensity));
    }
    update(true);
  };
}

// The Silk solver owns the mass, inertia, air drag, strand neighbours and
// body colliders. Add contact with the bed and hand-directed constraints on
// its *guide particles*. The same guides skin the ribbons and fibre atlas.

const unit=.0024;
const sat=x=>Math.min(1,Math.max(0,x));
function ease(a,b,x){const f=sat((x-a)/(b-a));return f*f*(3-2*f)}
const mix=(a,b,t)=>a+(b-a)*t;
const valid=new Set(['drape','sweep','tuck']);
const range=(p,j)=>Math.hypot(p[j]-p[j-3],p[j+1]-p[j-2],p[j+2]-p[j-1]);

export function sectionOf(g){
  const side=g.rest[0]>=0?'left':'right';
  return {side,section:g.type==='wisp'?'temple':g.type==='back'?'back':g.type==='tail'?'length':'side'};
}

// Anatomical sides, increasing distance from the scalp. Describe a smooth
// path with slack rather than scaling a lock or pushing its free end through
// a shoulder. Rear layers spread on a pillow, front layers meet the collar.
function path(out,g,d,mode,down,bed,rank){
  const s=g.rest[0]>=0?1:-1,x0=g.rest[0],y0=g.rest[1],z0=g.rest[2];
  const wisp=g.type==='wisp',back=g.type==='back',braid=g.type==='braid';
  const phase=g.id*2.39996+(back?1:0);
  const w=ease(0,36,d),spread=ease(5,103,d),curl=Math.sin(.056*d+phase);
  const sway=w*(2.7*curl+1.7*Math.sin(.097*d+phase*.35));
  let x=x0,y=y0-d,z=z0;
  if(mode==='sweep'||mode==='tuck'||back&&mode!=='drape'){
    const tuck=mode==='tuck',fan=mode==='sweep'?1:tuck ? .28 : .68;
    // Gather round the ear, then fan apart. The distal fibres have more
    // freedom to spread than the shorter temple hairs.
    const side=(tuck?34:35)+rank*(tuck?2:4);
    x=mix(x0,s*side,ease(0,back?82:35,d)*(back&&!mode ? .19 : 1));
    x+=s*(fan*(bed*(back?48:26)+10)*spread*(1+.22*rank)+sway);
    y+=w*((back?4:2)+rank)+spread*bed*fan*(8+7*rank);
    const drop=tuck?14:13;
    z=mix(z0,-drop+rank*4,ease(-12,back?55:104,d));
    z=mix(z,-42-11*bed+3*rank,ease(42,105,d))+sway*.51;
  }else{
    // A drape passes in front of the shoulder. Gravity pulls a raised
    // length onto the chest, where friction holds the diagonal sweep.
    const over=mode==='drape';
    const cross=ease(14,120,d),wide=rank*(wisp?5:12);
    x=mix(x0,s*((over?26:35)+wide),w);
    x+=s*((over?-1:1)*(over?28+32*bed:bed*12)*cross+sway);
    if(over)y+=cross*(11+10*bed)+w*(4+rank*4);
    z=mix(z0,(over?40:32)+rank*3,ease(0,wisp?54:40,d));
    z+=ease(49,118,d)*(5-8*bed)+1.25*sway;
    if(over&&bed&&!back&&!braid){
      const travel=Math.max(0,d-(wisp?26:0));
      const bend=Math.sin(.078*d+.6*rank+1.4);
      const curve=(.68*bend+.32*curl)*ease(8,45,d);
      const across=travel*(.83-.122*rank)*ease(-20,25,travel);
      const target=x0-s*(across*(1-.23*ease(55,162,d))+1.43*sway+5.5*curve);
      x=mix(x,target,bed);
      y=mix(y,y0-d+travel*(.434-.18*rank)*(1-.6*ease(68,160,d))+sway*1.2+3.7*curve,bed);
      z=mix(z,mix(z0,34+3*rank,ease(0,32,travel))+sway+4*spread,bed);
    }
    if(braid)x+=s*10*cross;
  }
  const flow=spread*bed*(back?46:31);
  out.set(x+flow*down.x,y+flow*.36*down.y,z);
  return out;
}

function relax(p,len,reverse,split){
  for(let j=reverse?len.length-1:1;j>0&&j<len.length;j+=reverse?-1:1){
    const i=3*j,dist=range(p,i);
    if(dist<1e-6)continue;
    const delta=1-len[j]/dist,a=j===1?0:split*delta,b=delta-a;
    for(let k=i;k<i+3;k++){
      const v=p[k]-p[k-3];
      p[k-3]+=a*v;p[k]-=b*v;
    }
  }
}

// Reconstruct the free part of each rendered ribbon with a smooth tangent
// at the boundary between scalp weights and guide weights. Preserve the
// cross-section. Never filter across two distinct ribbons or move a root.
const profiles=new WeakMap();
function fair(group,world){
  const {groom,it}=group;
  if(it.k==='HairBraid')return;
  let paths=profiles.get(it);
  if(!paths){
    paths=[];profiles.set(it,paths);
    const ix=it.o.geometry.index.array;
    let j=0,f=0;
    const record=(start,end,width)=>{
      const n=(end-start)/width;
      if(n<6||!Number.isInteger(n))return;
      let lo=1;
      while(lo<n-1&&!groom.which[start+width*lo])lo++;
      if(lo>=n-1)return;
      const a=Math.max(1,lo-4);
      paths.push({start:start*3,step:3*width,n,a,lo,tmp:new Float32Array(n*3)});
    };
    for(const [name,faces,count] of it.labels){
      if(name==='Fine flyaway groups'){
        let first=j,last=j;
        for(let k=f;k<f+3*faces;k+=6){
          const row=Math.min(ix[k],ix[k+1],ix[k+2]);
          if(row!==last){record(first,row,2);first=row}
          last=row+2;
        }
        record(first,j+count,2);
      }else if(/^(Loose |Temple wisp|Face framing lock)/.test(name)){
        const width=Math.max(ix[f],ix[f+1],ix[f+2])-j;
        if(width>1&&width<128)record(j,j+count,width);
      }
      j+=count;f+=faces*3;
    }
  }
  for(const {start,step,n,a,lo,tmp} of paths){
    const c=start+3*Math.floor(step/6);
    for(let i=0;i<n;i++){
      const k=c+i*step;
      for(let j=0;j<3;j++)tmp[i*3+j]=world[k+j];
    }
    // A compact cubic filter on the axis, with the blur radius expressed
    // in rows. The wider region at the pin prevents a visible elbow.
    for(let i=a;i<n-1;i++){
      const k=c+i*step,span=Math.min(i,n-i-1,i<lo+6?5:3);
      const fade=ease(a-1,lo+1,i);
      let dx=0,dy=0,dz=0,total=1;
      for(let j=1;j<=span;j++){
        const u=(i-j)*3,v=(i+j)*3,r=1-j/(span+1);
        dx+=r*(tmp[u]+tmp[v]-2*world[k]);
        dy+=r*(tmp[u+1]+tmp[v+1]-2*world[k+1]);
        dz+=r*(tmp[u+2]+tmp[v+2]-2*world[k+2]);
        total+=2*r;
      }
      const w=fade/total;
      for(let m=start+i*step,end=m+step;m<end;m+=3){
        world[m]+=dx*w;world[m+1]+=dy*w;world[m+2]+=dz*w;
      }
    }
  }
}

// Rebuild the tangent of each displaced strip for anisotropic lighting.
const steps=new WeakMap();
export {upload as uploadCapturedGroom,relax as relaxCapturedGuide};
function upload(group,hair){
  const {it,groom}=group,geo=it.o.geometry,{position,normal,strandLine}=geo.attributes;
  const world=groom.render(hair),p=position.array;
  fair(group,world);
  for(let j=0;j<p.length;j++)p[j]=world[j]*unit;
  position.needsUpdate=true;
  geo.boundingSphere=geo.boundingBox=null;
  if(normal)hair.normals(geo,it.map?.seams);
  if(!strandLine)return;
  let strips=steps.get(geo);
  if(!strips){
    strips=[];let i=0,f=0;
    const ix=geo.index.array;
    for(const [name,faces,n] of it.labels){
      const w=Math.max(ix[f],ix[f+1],ix[f+2])-i;
      if(name!=='Fine flyaway groups'&&w>1&&w<128&&n%w===0&&2*(n/w-1)*(w-1)===faces)
        strips.push([i,i+n,w]);
      i+=n;f+=faces*3;
    }
    steps.set(geo,strips);
  }
  const dst=strandLine.array;
  for(const [first,end,width] of strips)for(let j=first;j<end;j++){
    const a=3*(j-width<first?j:j-width),b=3*(j+width>=end?j:j+width);
    const x=p[b]-p[a],y=p[b+1]-p[a+1],z=p[b+2]-p[a+2],r=1/Math.sqrt(x*x+y*y+z*z+1e-18);
    dst[4*j]=x*r;dst[4*j+1]=y*r;dst[4*j+2]=z*r;
  }
  strandLine.needsUpdate=true;
}

// An observed anatomical surface curve, sampled directly from visible
// solved hair guide particles. Coordinates are metres in the body frame,
// so approaching an object does not hard-code its room location.
export function hairContactSites(sim,state){
  if(!sim?.hair?.groups||!sim.joints?.Head||!sim.root||!Number.isFinite(state.yaw))return [];
  const origin=new T.Vector3(state.x??0,state.platform??0,state.z??0);
  const inverseYaw=new T.Quaternion().setFromAxisAngle(new T.Vector3(0,1,0),-state.yaw);
  const world=p=>new T.Vector3().fromArray(p).multiplyScalar(unit).applyMatrix4(sim.root.matrixWorld);
  const head=sim.joints.Head.getWorldPosition(new T.Vector3());
  const byRegion=new Map();
  for(const group of sim.hair.groups){
    if(!group.on||!group.it.o.visible)continue;
    for(const guide of group.groom.guides){
      if(guide.parent||guide.m<3)continue;
      const {side,section}=sectionOf(guide),id='hair:'+side+'_'+section;
      const points=[];let radial=0;
      for(let j=1;j<guide.m;j++){
        const point=world(guide.p.slice(3*j,3*j+3));
        const normal=point.clone().sub(head);normal.y=0;
        const radius=normal.length();radial=Math.max(radial,radius);
        if(radius<1e-6)continue;
        normal.normalize().applyQuaternion(inverseYaw);
        const local=point.sub(origin).applyQuaternion(inverseYaw);
        if(!points.length||j===guide.m-1||local.distanceTo(new T.Vector3().fromArray(points.at(-1)))>.022){
          points.push([...local.toArray(),...normal.toArray()].map(x=>Math.round(x*1e5)/1e5));
        }
      }
      if(points.length<2)continue;
      if(!byRegion.has(id)||radial>byRegion.get(id).radial)byRegion.set(id,{id,kind:'hair',points,radial});
    }
  }
  return [...byRegion.values()].map(({radial,...row})=>row);
}

// In the native solver frame, before the room transform. A closed hand
// can support a lock only where both actual digit spheres meet the same
// segment and oppose each other. Keep the material coordinate on transfer.
export function hairPinch(hand,g,prior){
  const tips=hand?.probes?.filter(p=>p.tip&&p.r>0&&p.p?.isVector3);
  if(!tips?.length||!hand.thumb||!hand.index)return null;
  function nearest(q){
    return tips.reduce((a,b)=>q.distanceToSquared(a.p)<q.distanceToSquared(b.p)?a:b);
  }
  const a=nearest(hand.thumb),b=nearest(hand.index);
  if(a===b)return null;
  const mid=a.p.clone().lerp(b.p,.5);
  const line=new T.Line3(),point=new T.Vector3();
  let best=null;
  for(let i=prior?.id??1;i<(prior?prior.id+1:g.m);i++){
    line.start.fromArray(g.p,3*(i-1));line.end.fromArray(g.p,3*i);
    const t=prior?.t??line.closestPointToPointParameter(mid,true);
    line.at(t,point);
    const gap=Math.max(point.distanceTo(a.p)-a.r,point.distanceTo(b.p)-b.r)-g.radius[i];
    if(gap>0||a.p.clone().sub(point).dot(b.p.clone().sub(point))>=0)continue;
    if(!best||gap<best.gap)best={id:i,t,gap,mid,offset:prior?.offset??line.end.clone().sub(mid)};
  }
  return best;
}

// One per actor. No shared gesture history between a live resident, an
// appearance measurement, a camera recording or an out-of-order seek.
export function bindLocks(sim,point){
  const h=sim.hair;
  if(!h?.groups||!h.contact?.project)return;
  const a=new T.Vector3(),b=new T.Vector3(),down=new T.Vector3(),temp=new T.Vector3();
  const cache=new WeakMap();
  let grasp=null,priorTool=null,record=null,touched=null,stamp;
  const solve=(state,dt,reset,physicalModelMatrix)=>{
    const {action,target,progress=0,hairSet={}}=state;
    const active=action==='groom';
    const nextStamp=poseStamp(state,state.clock,true),cut=reset||sweepBreak(stamp,nextStamp);
    stamp=nextStamp;
    if(cut){grasp=null;priorTool=null;}
    if(state.actionId!==record?.actionId){
      record=null;touched=null;priorTool=null;
    }
    if(active&&!record)record={actionId:state.actionId,handGroom:target,contacts:0,travelMm:0};
    const op=state.toolContact;
    if(op&&(!record||record.tool!==op.tool)){
      record={actionId:state.actionId,tool:op.tool,surface:op.surface,
              frames:0,contacts:0,engagedGuides:0,travelMm:0,displacementMm:0,gripFrames:0};
      touched=new Set();priorTool=null;
    }
    const tool=toolFrame(state,sim,reset?null:priorTool,physicalModelMatrix);
    priorTool=tool?.gripVerified?tool:null;
    if(record&&tool){
      record.frames++;if(tool.gripVerified)record.gripFrames++;
      record.gripErrorMetres=tool.gripError;
    }
    const [hand,area]=active?String(target).split('_'):[];
    const grip=active?ease(.26,.34,progress)*(1-ease(.69,.76,progress)):0;
    const palm=grip&&point?.(hand);
    const q=h.q.clone().invert();
    down.set(0,-1,0).applyQuaternion(q);
    const override=state.headGravity;
    if(override?.length===3&&override.every(Number.isFinite)&&Math.hypot(...override)>.1)
      down.fromArray(override).normalize();
    const bedPose=state.posture==='lying'?(action==='sit'?1-ease(.02,.98,progress):1):
      action==='lie'?ease(.02,.98,progress):0;
    // Separate head turn from torso support. A turned head still lies on
    // the same horizontal quilt. Do not activate a bed during a backflip.
    const bed=bedPose*ease(.09,.63,-down.z);
    const pins=Array.isArray(state.hairPins)?state.hairPins:[];
    if(reset||!palm||grasp?.key!==target)grasp=null;
    const resample=Array.isArray(state.hairPins);
    if(!bed&&!active&&!tool&&!resample&&!Object.keys(hairSet||{}).length){
      h.stats.support={pressed:0,moving:0,stretched:0};
      return;
    }
    // Work in the rig's 2.4 mm units with room yaw already removed.
    const center=temp.set(0,610,0).applyQuaternion(h.q).add(h.o).y;
    // The compressible support under the skull falls away toward the
    // mattress. A roll of the head must not drag the whole bed with it.
    const mattress=.602/(unit*(sim.root.parent?.scale?.y||1));
    const floor=Math.max(mattress,center-53);
    const contact=h.contact;
    let stretched=0,pressed=0,moving=0;
    const rate=reset?1:1-Math.exp(-Math.max(.001,dt)*11);
    for(const group of h.groups){
      if(!group.on||!group.it.o.visible)continue;
      let dirty=false;
      for(const g of group.groom.guides){
        const {side,section}=sectionOf(g),{p,prev,len,m}=g;
        const braid=g.type==='braid'||g.type==='tail';
        const selected=side===hand&&(section===area||section==='side'&&area==='length'||braid&&area!=='temple');
        // Retain legacy saved styling. A contact-driven stroke records a
        // gesture label only; its actual drape remains in the live solver.
        const style=k=>!state.hairContactPlaced?.[k]&&hairSet?.[k];
        const current=style(side+'_'+section),low=section==='side'&&style(side+'_length');
        const fixed=valid.has(current)?current:null,tip=valid.has(low)?low:null;
        const pin=pins.find(v=>v?.layer===group.it.k&&v.guide===g.id&&v.xyz?.length===3&&
          v.xyz.every(Number.isFinite)&&Number.isFinite(v.at));
        if(!bed&&!fixed&&!tip&&!selected&&!pin&&!tool&&!(g.parent&&dirty))continue;
        let mem=cache.get(g);
        if(!mem){mem={before:p.slice()};cache.set(g,mem)}
        const {before}=mem;
        before.set(p);
        dirty=true;
        const rank=braid?0:g.type==='front'?2*(g.id%10)/9-1:
          g.type==='wisp'?2*(g.id%16)/15-1:2*((g.id-20)%16)/15-1;
        // A braid is one spine with children. Follow the solved tie instead
        // of moving each tuft to an independent absolute destination.
        if(g.parent){
          const parent=g.parent.p;
          for(let k=0;k<3;k++){
            const shift=parent[parent.length-3+k]-p[k];
            for(let j=k;j<p.length;j+=3)p[j]+=shift;
          }
        }
        let d=0;
        for(let j=1;j<m;j++){
          const i=3*j;d+=len[j];
          const tail=ease(37,84,d);
          const old=tip&&d>37?tip:fixed;
          const w=tip&&!fixed&&d>37?tail:1;
          const support=g.type==='back'?1:g.type==='wisp' ? .61 : .47;
          let strength=old?w:bed*support;
          if(g.parent||g.type==='braid'&&!old)strength=0;
          if(!strength)continue;
          path(a,g,d,old,down,bed,rank);
          if(tip&&d>37&&tail<1&&fixed)a.lerp(path(b,g,d,fixed,down,bed,rank),1-tail);
          a.applyQuaternion(h.q).add(h.o);
          const k=rate*strength*ease(0,15,d);
          for(let r=i;r<i+3;r++)p[r]+=k*(a.getComponent(r-i)-p[r]);
        }
        // Retain the actual contact offset. Initial acquisition, loss of
        // opposition and discontinuities supply no displacement or impulse.
        let held;
        if(selected&&palm&&!g.parent){
          if(!grasp)grasp={key:target,rows:new Map()};
          const previous=grasp.rows.get(g);
          const pick=hairPinch(sim.contact15?.hands?.[hand==='left'?'L':'R'],g,previous);
          if(pick){grasp.rows.set(g,pick);record.contacts++;}
          else grasp.rows.delete(g);
          if(pick&&previous){
            const distance=pick.mid.distanceTo(previous.mid);
            pick.travel=(previous.travel??0)+distance;
            record.travelMm=Math.max(record.travelMm,pick.travel*unit*1000);
            temp.copy(pick.mid).add(pick.offset);
            const diff=a.copy(temp).sub(b.fromArray(p,3*pick.id)).clampLength(0,distance);
            temp.copy(b).add(diff);
            for(let j=1;j<m;j++){
              const f=grip*Math.exp(-.17*(j-pick.id)**2);
              b.fromArray(p,3*j).addScaledVector(diff,f).toArray(p,3*j);
            }
            held=pick;
            moving++;
          }
        }
        // A bristle tool can engage any visible guide it physically intersects;
        // an anatomical target is an intention, never a contact whitelist.
        if(tool)for(let j=1;j<m;j++)contactParticle(tool,g,p,3*j);
        const id=pin?Math.max(1,Math.round(sat(pin.at)*(m-1))):0;
        if(pin)temp.fromArray(pin.xyz).applyQuaternion(h.q).add(h.o);
        for(let pass=0;pass<(reset?7:3);pass++){
          if(pin){
            const pull=a.copy(temp).sub(b.fromArray(p,id*3)).clampLength(0,9);
            b.addScaledVector(pull,.68).toArray(p,id*3);
          }
          relax(p,len,true,.5);relax(p,len,false,.4);
          for(let j=1;j<m;j++){
            const i=3*j,r=g.radius[j],level=mix(floor,mattress,ease(24,116,j*len[j]));
            contact.project(p,i,r,1);
            if(bed&&p[i+1]<level+r){
              p[i+1]+=bed*(level+r-p[i+1]);
              if(pass===0)pressed++;
            }
          }
        }
        if(held&&!pin){
          // Alternate a backward reach from the fingertip contact with a
          // forward reach from the fixed root. A single pull followed by
          // length projection lets the hand outrun the hair mid-stroke.
          const tip=held.id*3,anchor=before.subarray(0,3);
          const pressure=grip;
          const aim=a.fromArray(p,tip).lerp(temp,pressure).clone();
          for(let k=0;k<6;k++){
            aim.toArray(p,tip);
            for(let j=held.id-1;j>=1;j--){
              a.fromArray(p,3*j+3);
              b.fromArray(p,3*j).sub(a).setLength(len[j+1]).add(a).toArray(p,3*j);
              contact.project(p,3*j,g.radius[j],1);
            }
            p.set(anchor);
            for(let j=1;j<=held.id;j++){
              a.fromArray(p,3*j-3);
              b.fromArray(p,3*j).sub(a).setLength(len[j]).add(a).toArray(p,3*j);
            }
            if(b.distanceToSquared(aim)<.01)break;
          }
        }
        // One root-to-tip solve makes every material segment inextensible.
        // A supported point slides on the plane instead of losing length.
        for(let j=1;j<m;j++){
          const i=3*j;
          a.fromArray(p,i-3);b.fromArray(p,i).sub(a);
          if(b.lengthSq()<1e-12)b.copy(g.t[j]).applyQuaternion(h.q);
          b.setLength(len[j]);
          const level=mix(floor,mattress,ease(24,116,j*len[j]));
          if(bed>.999&&a.y+b.y<level+g.radius[j]){
            const dy=Math.min(len[j],Math.max(-len[j],level+g.radius[j]-a.y));
            if(Math.hypot(b.x,b.z)<1e-7)b.x=1;
            const f=Math.sqrt(Math.max(0,len[j]**2-dy**2))/Math.hypot(b.x,b.z);
            b.set(b.x*f,dy,b.z*f);
          }
          a.add(b).toArray(p,i);
          stretched=Math.max(stretched,Math.abs(range(p,i)/len[j]-1));
          const friction=bed&&p[i+1]<level+g.radius[j]+1 ? .89 : .16;
          for(let r=i;r<i+3;r++){
            const velocity=reset?0:(before[r]-prev[r])*(1-friction);
            prev[r]=p[r]-velocity;
          }
        }
        if(tool?.guides.has(g)){
          let displacement=0;
          for(let j=3;j<p.length;j+=3)displacement=Math.max(displacement,
            Math.hypot(p[j]-before[j],p[j+1]-before[j+1],p[j+2]-before[j+2]));
          tool.displaced=Math.max(tool.displaced,displacement*unit*1000);
        }
      }
      if(dirty||resample)upload(group,h);
    }
    h.stats.support={pressed,moving,stretched};
    if(record&&tool?.contacts){
      record.contacts+=tool.contacts;
      for(const guide of tool.guides)touched.add(guide);
      record.engagedGuides=touched.size;
      record.travelMm+=tool.travel*1000;
      record.displacementMm=Math.max(record.displacementMm,tool.displaced);
    }
  };
  solve.evidence=()=>record?{...record}:null;
  const allGuides=()=>h.groups.flatMap(group=>group.groom?.guides??[]);
  solve.checkpoint=()=>{
    const guides=allGuides();
    return {record,stamp,priorTool:priorTool&&{tool:priorTool.tool,center:priorTool.center},
      touched:touched&&[...touched].map(g=>guides.indexOf(g)),
      grasp:grasp&&{key:grasp.key,rows:[...grasp.rows].map(([g,p])=>[guides.indexOf(g),p])},
      guides:guides.map(({p,prev,id})=>({p,prev,id})),q:h.q,o:h.o};
  };
  solve.restoreCheckpoint=row=>{
    const guides=allGuides();
    if(row.guides.length!==guides.length)throw RangeError('Hair guide count changed');
    for(const [i,g] of guides.entries()){
      const saved=row.guides[i];
      if(g.id!==saved.id||g.p.length!==saved.p.length||g.prev.length!==saved.prev.length)
        throw RangeError('Hair guide binding changed');
      g.p.set(saved.p);g.prev.set(saved.prev);
    }
    h.q.copy(row.q);h.o.copy(row.o);
    ({record,stamp,priorTool}=row);
    touched=row.touched&&new Set(row.touched.map(i=>guides[i]));
    grasp=row.grasp&&{key:row.grasp.key,rows:new Map(row.grasp.rows.map(([i,p])=>[guides[i],p]))};
  };
  return solve;
}
