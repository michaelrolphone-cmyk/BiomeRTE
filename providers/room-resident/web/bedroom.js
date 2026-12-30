import {roomTextileResolution} from './room_textile_lod.js';
import {immediate,runScene} from './textile_async.js';
// Dimensions are metres. Local furniture coordinates face +Z. Keep contact points
// in sync with the resident rig and navigation model when moving interaction props.
import * as THREE from 'three';
import catalog from './objects.json' with {type:'json'};
import {buildCollegeInventory} from './college_inventory.js';
import { RoundedBoxGeometry } from 'three/addons/geometries/RoundedBoxGeometry.js';
import { Reflector } from 'three/addons/objects/Reflector.js';
import { mergeGeometries } from 'three/addons/utils/BufferGeometryUtils.js';

const PI = Math.PI, TAU = 2 * PI;
const {sin, cos, abs, max, min, pow} = Math;
const clamp = x => min(1, max(0, x));
const ease = t => {
  const x=clamp(t);
  return x*x*(3-2*x);
};
const vec = (...xyz) => new THREE.Vector3(...xyz);
const [wood, walnut, cream, shell, clay, metal, gold, moss, ink] =
  [0xbc7850, 0x683d34, 0xfff0d9, 0xeec4ac, 0xbe725b, 0xb48145, 0xf3c485, 0x487f71, 0x26434b];
const wardrobe = {rose: 0xc45769, sage: 0x5e9f89, indigo: 0x5964a0};
// Folded widths share a single rail behind the moving glass door. Each pair
// has a top, a lower garment and a binding colour from the Portrait palette.
export const portrait = {
  Pink:[0xca6f9a,0xd781a3,0xffc0cf], Blush:[0xe8bdb6,0xd8d493,0xd5a19d],
  Berry:[0xa92950,0xe9bbb7,0x861839], Stripe:[0xf7f3e9,0x8099b8,0xaf263c],
  Ivory:[0xf4f2e9,0x283045,0xe4decc], Swim:[0x222341,0x222341,0xdfdceb],
  Sport:[0x20233f,0x20233f,0xb6b5d8], Short:[0xca6f9a,0xd781a3,0xffc0cf],
  Studio:[0x284552,0x223949,0x549d99]
};
const rail = new Map();
for(const entry of Object.values(catalog)){
  if(!entry.outfit)continue;
  rail.set(entry.outfit,entry);
  if(entry.look)portrait[entry.outfit]=entry.look.colors.map(hex=>Number.parseInt(hex.slice(1),16));
}

// The hand and the visible garment must follow the same curve. Pull along
// the hanger first, then turn in the clear space in front of the cabinet.
export function closetPose(name,t=0,objects){
  const slot=railPosition(name,t);
  if(!objects||!name) return slot;
  const outfit='outfit_'+name.toLowerCase();
  const id=objects?.[outfit]?outfit:'closet';
  const override=objects?.[id];
  if(!override) return slot;
  const [x,y,z,a=0]=override,[cx,cy,cz]=catalog[id].center;
  const dx=slot.x-cx,dz=slot.z-cz;
  return {x:x+dx*cos(a)+dz*sin(a), y:y+slot.y-cy,
    z:z+dz*cos(a)-dx*sin(a),angle:slot.angle+a};
}
function railPosition(name,t){
  const item=rail.get(name);
  const reach=ease((t-.305)/.245);
  if(!item) return {x:({rose:1.24,sage:1.53,indigo:1.80})[name]??1.53,
    y:1.72-.23*reach,z:-2.1+.31*reach,angle:.91-.51*reach};
  // The folded panels are only 26 mm apart. Slide a full panel width
  // straight out before moving sideways, opening the fold and turning.
  const [x,,z]=item.center,pull=ease((t-.305)/.147),turn=ease((t-.452)/.098);
  return {x:x+(.38*(1.59-x)-.057)*turn,y:1.72+.028*sin(PI*pull)-.23*reach,
    z:z+.43*pull-.05*turn,angle:PI/2+(.514-PI/2)*turn};
}

function paint(w, h, draw) {
  const el = document.createElement('canvas');
  el.width = w;
  el.height = h;
  const ctx = el.getContext('2d');
  draw(ctx, w, h);
  const map = new THREE.CanvasTexture(el);
  map.colorSpace = THREE.SRGBColorSpace;
  map.anisotropy = 4;
  return map;
}

function ellipse(ctx, x, y, a, b, angle, color) {
  ctx.beginPath();
  ctx.ellipse(x, y, a, b, angle, 0, TAU);
  ctx.fillStyle = color;
  ctx.fill();
}

function floorboards(ctx, w, h, legacy) {
  let seed = 42;
  const rnd = () => (seed = 16807 * seed % 2147483647) / 2147483647;
  ctx.fillStyle = '#915944';
  ctx.fillRect(0, 0, w, h);
  const n = 26, pitch = h/n;
  for (let i=0; i<n; i++) {
    for (let x=-i%3*122; x<w; x+=366) {
      const y = i*pitch;
      ctx.fillStyle = 'hsl('+(24+rnd()*5)+' 50% '+(65+rnd()*11)+'%)';
      ctx.fillRect(x+1, y+.7, 365.3, pitch-.6);
      ctx.fillStyle = '#fff1d942';
      ctx.fillRect(x+1,y+1,365,1.5);
      for(let j=0;j<68;j++) {
        const a=x+rnd()*318, b=y+rnd()*pitch;
        const len=min(x+365-a,12+rnd()*120);
        ctx.strokeStyle = j%3 ? '#813f2220' : '#fff7d447';
        ctx.lineWidth = rnd()*1.5;
        ctx.beginPath();
        ctx.moveTo(a,b);
        ctx.bezierCurveTo(a+len*.27,b+3*rnd(), a+len*.5,b-2*rnd(),a+len,b);
        ctx.stroke();
      }
    }
  }
  // For new rooms only the perimeter shade is painted into the floor. Furniture shadows
  // follow the objects when someone rearranges the room.
  ctx.scale(w/6,h/5);
  ctx.translate(3,2.5);
  if(legacy){
    for(const [x,z,a,b] of [[-1.88,-1.27,1.8,2.3],[.15,-2.23,1.7,.7],[1.96,-2.2,2,.86],
                              [-2.79,1.22,.63,2.16],[2.99,.48,.22,1.15]]) {
      ctx.shadowColor = '#3e140c99';
      ctx.shadowBlur = w*.027;
      ctx.fillStyle = '#582c171f';
      ctx.fillRect(x-a/2,z-b/2,a,b);
    }
    ctx.shadowBlur=0;
  }
  for(let i=0;i<4;i++) {
    ctx.rotate(PI/2);
    const z = i%2 ? -2.5 : -3;
    const g=ctx.createLinearGradient(0,z,0,z+.34);
    g.addColorStop(0,'#40180866');
    g.addColorStop(1,'#40180800');
    ctx.fillStyle=g;
    ctx.fillRect(-3,z,6,.34);
  }
}

function rug(ctx,w,h) {
  ctx.translate(w/2,h/2);
  ctx.scale(w/2,h/2);
  ctx.fillStyle='#efe4ca';
  ctx.fillRect(-1,-1,2,2);
  for(const [r,col] of [[.98,'#a65549'],[.97,'#ffc59c'],[.952,'#b96955'],[.91,'#a0534c'],
                         [.9,'#ebc69d'],[.806,'#973e32'],[.793,'#edc89d'],[.785,'#f6e4c4']]) {
    ellipse(ctx,0,0,r,r,0,col);
  }
  for(let i=0;i<60;i++){
    ctx.rotate(TAU/60);
    ellipse(ctx,0,.853,.018,.036,0,'#a35943');
    ellipse(ctx,.038,.845,.014,.029,1,'#657f67');
  }
  for(let i=0;i<24;i++){
    ctx.rotate(TAU/24);
    ellipse(ctx,0,.645,.024,.102,0,'#e2c096');
    ellipse(ctx,.067,.535,.016,.048,-.17,'#db8d73');
    ellipse(ctx,.052,.393,.018,.051,.7,'#829685');
    ellipse(ctx,0,.26,.03,.06,0,'#d9a175');
  }
  ellipse(ctx,0,0,.18,.18,0,'#e2bd8c');
  ellipse(ctx,0,0,.135,.135,0,'#bd6c54');
  ctx.strokeStyle='#54321f20';
  ctx.lineWidth=.0013;
  for(let i=-1;i<1;i+=.005){
    ctx.beginPath();
    ctx.moveTo(-1,i);
    ctx.lineTo(1,i);
    ctx.stroke();
  }
}

function artwork(ctx,w,h) {
  ctx.scale(w,h);
  ctx.fillStyle = '#f9e3c7';
  ctx.fillRect(0,0,1,1);
  ellipse(ctx,.66,.27,.175,.14,0,'#ea754e');
  ellipse(ctx,.98,.9,.86,.48,-.14,'#da9779');
  ellipse(ctx,.15,1,.94,.39,.25,'#b75944');
  ellipse(ctx,1,1,.9,.29,0,'#537274');
  ctx.strokeStyle = '#173a40';
  ctx.lineWidth=.009;
  for(let i=0;i<4;i++){
    const bias = .21+i*.17, end = i%2 ? .44 : .14;
    ctx.beginPath();
    ctx.moveTo(.21,1);
    ctx.quadraticCurveTo(bias,.6,bias,end);
    ctx.stroke();
    for(let j=0;j<8;j++){
      const t = j/8;
      const side = j%2 ? 1 : -1;
      ellipse(ctx, bias*(1-t*t)+.21*t*t+.054*side,
              end*(1-t)**2+1.2*t*(1-t)+t*t,.034,.1,side*.9,i%2 ? '#225653' : '#194344');
    }
  }
}

function landscape(ctx,w,h) {
  const sky=ctx.createLinearGradient(0,0,0,h);
  sky.addColorStop(0,'#77c2df');
  sky.addColorStop(.69,'#fff2db');
  ctx.fillStyle=sky;
  ctx.fillRect(0,0,w,h);
  ctx.scale(w,h);
  ellipse(ctx,.69,.28,.073,.09,0,'#ffffd5');
  for(let i=0;i<9;i++)
    ellipse(ctx,.2+i*.049,.25-.035*sin(i),.083,.04,0,'#ffffffad');
  for(let i=0;i<3;i++){
    ctx.fillStyle=['#a2bfcb','#7da7a3','#5c8275'][i];
    ctx.beginPath(); ctx.moveTo(0,1);
    for(let j=0;j<=100;j++){
      const x=j/100;
      ctx.lineTo(x,.51+i*.13+.071*sin(x*10+i*2)+.017*cos(x*22+i));
    }
    ctx.lineTo(1,1); ctx.fill();
  }
  for(let i=0;i<34;i++) {
    const x=i/33, y=.78+.12*sin(i*.4)+.05*cos(i*31);
    ctx.fillStyle=i%3 ? '#376969' : '#588575';
    ctx.beginPath(); ctx.moveTo(x-.061,1); ctx.lineTo(x,y); ctx.lineTo(x+.061,1); ctx.fill();
  }
}

function group(parent,x=0,y=0,z=0,angle=0) {
  const g = new THREE.Group();
  g.position.set(x,y,z);
  g.rotation.y=angle;
  parent.add(g);
  return g;
}

import {textileReading} from './textile_physics.js';
import {textileController,sceneSolver} from './textile_view.js';
import {quiltController,authoredCollider,collisionShapes} from './room_fabric.js';
export function buildBedroom(scene, renderer, {legacy=false,inventory=true,observerShadows=false}={}) {
  const lite = ['1','true'].includes(renderer.domElement.dataset.lite);
  renderer.shadowMap.enabled=!lite;
  renderer.shadowMap.type=THREE.PCFSoftShadowMap;
  renderer.toneMapping=THREE.NeutralToneMapping;
  renderer.toneMappingExposure=1.1;

  const root=group(scene), fixed=group(root);
  root.name='Bedroom';
  // Keep the authored local transforms when splitting the room into movable
  // assemblies. Each part is batched only with parts of the same assembly.
  const source=new Map(),items=new Map();
  function item(id,parent,...transform){
    if(source.has(id)||!catalog[id])throw Error('Invalid room object '+id);
    const node=group(parent,...transform);
    source.set(id,node);
    return node;
  }
  function movable(id,parent){
    const {name,center}=catalog[id];
    const pivot=group(parent,...center);
    pivot.name=name;
    pivot.userData.roomObject=id;
    const parts=group(pivot,-center[0],-center[1],-center[2]);
    items.set(id,{pivot,parts});
    return parts;
  }
  // Samples are absolute. Resting contents inherit their support's motion
  // only until the simulation supplies a separate pose for that object.
  const order=[];
  function register(id){
    const o=items.get(id);
    if(o.rest) return;
    const {support,center}=catalog[id];
    o.rest=vec(...center);
    if(support){
      register(support);
      o.base=items.get(support);
    }
    order.push([id,o]);
  }
  function placeObjects(objects){
    for(const [id,{pivot,rest,base}] of order){
      const at=objects?.[id];
      if(at){
        pivot.position.fromArray(at);
        pivot.rotation.set(at[4]??0,at[3]??0,0,'YXZ');
      }else if(base){
        pivot.quaternion.copy(base.pivot.quaternion);
        pivot.position.copy(rest).sub(base.rest).applyQuaternion(pivot.quaternion)
          .add(base.pivot.position);
      }else{
        pivot.position.copy(rest);
        pivot.quaternion.identity();
      }
    }
  }
  const solid = new THREE.MeshStandardMaterial({vertexColors:true, roughness:.78});
  const brass = new THREE.MeshStandardMaterial({vertexColors:true, roughness:.32,metalness:.44});
  const vanityGlow = new THREE.MeshStandardMaterial({vertexColors:true,emissive:0xffc282});
  const stringGlow = new THREE.MeshStandardMaterial({vertexColors:true,emissive:0xffbd74});
  const sky = new THREE.MeshBasicMaterial({map:paint(768,512,landscape)});
  const stars = new THREE.MeshBasicMaterial({transparent:true,depthWrite:false,map:paint(768,512,(ctx,w,h)=>{
    ctx.scale(w,h);
    for(let i=0;i<65;i++){
      const x=.5+.486*sin(i*43.71), y=.215+.184*cos(i*7.2), r=.0014+(i%4)*.00054;
      ellipse(ctx,x,y,r,1.42*r,0,'#f6f3e3');
    }
    ellipse(ctx,.69,.28,.066,.09,0,'#ffefcd');
    ctx.globalCompositeOperation='destination-out';
    ellipse(ctx,.669,.258,.066,.089,0,'#ffffff');
  })});
  const glass = new THREE.MeshStandardMaterial({color:0x93b6ab, roughness:.21,transparent:true,
    opacity:.19,depthWrite:false});
  glass.name='Wardrobe glass';
  const blush = new THREE.MeshStandardMaterial({color:0xc45769});
  const panel = draw => new THREE.MeshStandardMaterial({map:paint(512,512,draw)});
  const print=panel(artwork);
  const weave=panel((ctx,w,h)=>{
    ctx.fillStyle='#ba794b';
    ctx.fillRect(0,0,w,h);
    for(let i=0;i<58;i++){
      ctx.fillStyle='#f6ca89';
      ctx.fillRect(i*9,0,3,h);
    }
    for(let i=0;i<112;i++){
      ctx.fillStyle=i%2 ? '#dc9b62' : '#f0c187';
      ctx.fillRect(0,i*4.6,w,3);
    }
  });

  // Solid details share one vertex-colour buffer per material and moving part.
  // This also keeps the cost of the two extra mirror passes predictable.
  const finishes=new Map(),editable=[];
  function tint(key,base,gain=1,coverage=1){
    if(!finishes.has(key)) finishes.set(key,{ranges:[],a:'original',b:'original',blend:0});
    return {key,base,gain,coverage};
  }
  function part(parent,geometry,color,x,y,z,material=solid) {
    if (color?.isMaterial) material=color;
    if (material.vertexColors) {
      const c=new THREE.Color(color.base ?? color), data=new Float32Array(geometry.attributes.position.count*3);
      // The ratio between vertex and base brightness preserves baked shading.
      if(color.key) geometry.userData.tint={...color,gain:color.gain/(c.r+c.g+c.b || 1)};
      for(let i=0;i<data.length;i+=3) c.toArray(data,i);
      geometry.setAttribute('color',new THREE.BufferAttribute(data,3));
    }
    const mesh=new THREE.Mesh(geometry,material);
    parent.add(mesh);
    mesh.position.set(x,y,z);
    return mesh;
  }
  function pack(parent) {
    parent.updateWorldMatrix(true,true);
    const inv=parent.matrixWorld.clone().invert(), buckets=new Map();
    parent.traverse(o=>{
      if(!o.isMesh || o.isReflector) return;
      const geo=o.geometry.index ? o.geometry.toNonIndexed() : o.geometry;
      geo.userData.tint=o.geometry.userData.tint;
      geo.applyMatrix4(new THREE.Matrix4().multiplyMatrices(inv,o.matrixWorld));
      if(!buckets.has(o.material)) buckets.set(o.material,[]);
      buckets.get(o.material).push(geo);
    });
    parent.clear();
    for(const [mat,geos] of buckets){
      const obj=new THREE.Mesh(mergeGeometries(geos),mat);
      // Save only the authored colours of editable ranges, including the
      // plaster's baked corner shading. Never blend from last frame's values.
      const batch={buffer:obj.geometry.attributes.color,start:Infinity,end:0,dirty:false};
      let offset=0;
      for(const g of geos){
        const swatch=g.userData.tint;
        if(swatch){
          const source=g.attributes.color.array;
          finishes.get(swatch.key).ranges.push({...swatch,offset,source,batch});
          batch.start=min(batch.start,offset);
          batch.end=offset+source.length;
        }
        offset+=g.attributes.position.count*3;
      }
      if(batch.end) editable.push(batch);
      obj.castShadow=mat===solid || mat===brass || mat===weave;
      obj.receiveShadow=mat!==sky;
      parent.add(obj);
    }
  }
  const box = (p,x,y,z,w,h,d,c,r=0,m) => part(p,r ?
    new RoundedBoxGeometry(w,h,d,1,r) : new THREE.BoxGeometry(w,h,d),c,x,y,z,m);
  const oval = (p,x,y,z,w,h,d,c,m) => part(p,new THREE.SphereGeometry(1,lite?7:10,lite?5:7).scale(w/2,h/2,d/2),c,x,y,z,m);
  const cylinder = (p,x,y,z,r,h,c,rb=r,m,n=18) => part(p,new THREE.CylinderGeometry(r,rb,h,n),c,x,y,z,m);
  const disc = (p,x,y,z,r,d,c,m) => {
    const o=cylinder(p,x,y,z,r,d,c,r,m,48);
    o.rotation.x=PI/2;
    return o;
  };
  const rod = (p,a,b,r,c,m) => {
    const d=vec(...b).sub(vec(...a)),center=vec(...a).addScaledVector(d,.5);
    const o=cylinder(p,...center.toArray(),r,d.length(),c,r,m,8);
    o.quaternion.setFromUnitVectors(vec(0,1,0),d.normalize());
    return o;
  };
  const line=(p,coords,r,c,m)=>part(p,new THREE.TubeGeometry(
    new THREE.CatmullRomCurve3(coords.map(a=>vec(...a))),coords.length*3,r,6,false),c,0,0,0,m);
  function flowers(parent,x,y,z,s=1,green=false){
    const plant=group(parent,x,y,z);
    plant.scale.setScalar(s);
    cylinder(plant,0,.083,0,.099,.166,green?clay:cream,.07);
    cylinder(plant,0,.165,0,.102,.02,green?shell:gold);
    cylinder(plant,0,.178,0,.093,.008,walnut);
    for(let i=0;i<12;i++){
      const a=i*2.4,r=.075+.01*i,h=.31+.11*cos(i*3.1);
      const bx=r*sin(a),bz=r*cos(a);
      rod(plant,[0,.15,0],[bx,h,bz],.0043,moss);
      const leaf=group(plant,bx,h,bz,a);
      oval(leaf,0,.016,0,.08,.034,.175,i%2 ? moss : 0x709764).rotation.x=.58;
      if(!green && i%2===0){
        for(let j=0;j<5;j++)
          oval(leaf,.033*sin(j*TAU/5),.076+.015*cos(j*TAU/5),.03*cos(j*TAU/5),.051,.058,.048,i%4 ? 0xf19c8b : cream);
        oval(leaf,0,.097,0,.046,.055,.047,0xeeb451);
      }
    }
  }

  const mirrors=[];
  let viewContext,viewFrame;
  function reflectionContext(key,frame){viewContext=key;viewFrame=frame}
  function mirror(name,geo,x,y,z,angle=0) {
    const live=renderer.domElement.dataset.presentation==='1';
    const size=lite?384:live?512:896;
    const phase=mirrors.length;
    let reflectedContext,lastReflection=-Infinity;
    const surface=new Reflector(geo,{textureWidth:size,textureHeight:size,multisample:0,
      color:0xb5b8ba,clipBias:.001});
    surface.position.set(x,y,z);
    surface.name=name;
    surface.rotation.y=angle;
    const reflect=surface.onBeforeRender;
    surface.onBeforeRender=function (gl,world,eye) {
      // Only one reflection bounce. A mirror viewing the other cannot induce
      // recursion or sample a texture that is currently being written.
      if(mirrors.some(m=>m.camera===eye)) return;
      // Reuse a recent one-bounce image only in the observer. Alternate
      // expensive reflection passes while the main view advances at 30 Hz.
      if(live){
        const now=performance.now();
        if(reflectedContext===viewContext&&now-lastReflection<220&&
            (now-lastReflection<120||viewFrame%2!==phase))return;
        reflectedContext=viewContext;lastReflection=now;
      }
      const others=mirrors.filter(m=>m!==surface && m.visible);
      others.forEach(m=>m.visible=false);
      try { reflect.call(surface,gl,world,eye); }
      finally { others.forEach(m=>m.visible=true); }
    };
    mirrors.push(surface);
    root.add(surface);
  }

  // Walls are single sided so the observer can see through the near wall.
  const wallHeight=2.94;
  const groundMat=new THREE.MeshStandardMaterial({roughness:.59,map:paint(1536,1280,(ctx,w,h)=>floorboards(ctx,w,h,legacy))});
  groundMat.name='Floorboards';
  // Keep architectural surfaces independently addressable for observer
  // cutaways. They are still permanent scene geometry for resident vision.
  const floor=group(fixed),ceiling=group(fixed);
  floor.name='Floor';ceiling.name='Ceiling';
  part(floor,new THREE.PlaneGeometry(6,5),groundMat,0,0,0).rotation.x=-PI/2;
  box(floor,0,-.076,0,6.03,.148,5.03,walnut,.022);
  part(ceiling,new THREE.PlaneGeometry(6,5),cream,0,wallHeight,0).rotation.x=PI/2;
  for (const [x,z,a,w,base] of [[0,-2.5,0,6,0xe3a895],[-3,0,PI/2,5,cream],
                                [3,0,-PI/2,5,0xedd6bb],[0,2.5,PI,6,0xf1ccb8]]){
    const wall=group(fixed,x,0,z,a);
    wall.name='Wall '+x+','+z;
    const plaster=part(wall,new THREE.PlaneGeometry(w,wallHeight,32,16),tint('walls',base),0,wallHeight/2,0);
    const color=plaster.geometry.attributes.color,uv=plaster.geometry.attributes.uv;
    for(let i=0;i<uv.count;i++){
      const u=uv.getX(i),v=uv.getY(i);
      const shade=1-.24*(pow(abs(2*u-1),12)+pow(abs(2*v-1),12));
      color.setXYZ(i,color.getX(i)*shade,color.getY(i)*shade,color.getZ(i)*shade);
    }
    // Keep the cutaway wall completely flush.
    if(z===2.5) {
      part(wall,new THREE.PlaneGeometry(w,.96),tint('paneling',0xab6960,.85),0,.48,.006);
      part(wall,new THREE.PlaneGeometry(w,.055),cream,0,.968,.009);
      part(item('print',root,-.12,0,2.488,PI),new THREE.PlaneGeometry(1.21,1.36),print,0,1.91,0);
      // Relief layers facing inward keep the entry visible from the resident's
      // perspective, including through the mirrors, and out of cutaway shots.
      const entry=group(wall,-2.03,0,.017);
      const panelFace=(x,y,w,h,depth,c)=>part(entry,new THREE.PlaneGeometry(w,h),c,x,y,depth);
      panelFace(0,1.137,1.054,2.274,0,cream);
      panelFace(0,1.096,.929,2.192,.003,walnut);
      panelFace(0,1.087,.906,2.174,.006,moss);
      for(const x of [-.192,.192]) for(const y of [.602,1.584]){
        panelFace(x,y,.34,.896,.008,ink);
        panelFace(x,y,.317,.866,.01,0x559181);
        panelFace(x,y,.299,.844,.012,moss);
      }
      part(entry,new THREE.CircleGeometry(.047,24),gold,.376,1.025,.018,brass);
      panelFace(.314,1.025,.161,.026,.022,metal);
      continue;
    }
    box(wall,0,.443,.008,w,.886,.014,tint('paneling',0xc68470));
    for(let i=-w/2+.08;i<w/2;i+=.17) box(wall,i,.44,.018,.022,.856,.012,tint('paneling',0xd89580,1.14));
    for(const [y,h,d,c] of [[.06,.12,.052,cream],[.89,.065,.046,cream],[.924,.019,.063,shell],
                         [2.87,.126,.04,cream],[2.80,.04,.064,shell],[2.917,.042,.1,cream]]) {
      box(wall,0,y,d/2,w,h,d,c);
    }
  }
  const mat=item('rug',root);
  const carpet=part(mat,new THREE.CircleGeometry(1,96).scale(1.84,1.425,1),panel(rug),.21,.009,.68);
  carpet.material.name='Rug';
  carpet.rotation.x=-PI/2;
  cylinder(mat,.21,.004,.68,1,.008,0xc48267,1,solid,72).scale.set(1.84,1,1.425);

  // Keep the ceiling and walls out of the shadow-casting set so exterior
  // sun and moon lights can light the interior through the window.
  const architecture=group(root);
  while(fixed.children.length) architecture.add(fixed.children[0]);
  architecture.name='Architecture';
  // Batch each structural assembly independently so hiding the near
  // obstructing wall never erases the far wall, floor or ceiling.
  for(const assembly of architecture.children){
    assembly.userData.observerStructure=true;
    pack(assembly);
    assembly.traverse(o=>o.castShadow=false);
  }

  function picture(parent,x,y,z,w,h) {
    box(parent,x,y,z,w+.075,h+.075,.043,walnut,.01);
    box(parent,x,y,z+.023,w+.042,h+.042,.01,gold,.004,brass);
    box(parent,x,y,z+.031,w,h,.01,cream);
    part(parent,new THREE.PlaneGeometry(w-.082,h-.082),print,x,y,z+.037);
  }

  function pillow(parent,x,y,z,w,h,d,c,tilt=0,turn=0) {
    // A pinched superellipsoid keeps the centre stuffed and the seam taut.
    const g=new THREE.SphereGeometry(1,24,15);
    const a=g.attributes.position;
    const curve=t=>Math.sign(t)*pow(abs(t),.58);
    for(let i=0;i<a.count;i++){
      const x=curve(a.getX(i)), y=curve(a.getY(i)), z=curve(a.getZ(i));
      a.setXYZ(i,w*.5*x*(1+.08*z*z), h*.5*y*(1-.18*x*x+.035*sin(17*x)*pow(abs(z),3)),
        d*.5*z*(1+.09*x*x));
    }
    g.computeVertexNormals();
    const o=part(parent,g,c,x,y,z);
    o.rotation.order='YXZ';
    o.rotation.set(tilt,turn,0);
    return o;
  }

  const bed=item('bed',fixed,-1.88,0,0);
  for(const x of [-.74,.74]) for(const z of [-2.26,-.29]) {
    cylinder(bed,x,.119,z,.056,.238,walnut,.042);
    cylinder(bed,x,.031,z,.048,.062,metal,.046,brass);
  }
  box(bed,0,.248,-1.28,1.72,.218,2.24,wood,.055);
  box(bed,0,.32,-1.28,1.716,.02,2.24,walnut,.008);
  box(item('mattress',bed),0,.442,-1.27,1.654,.236,2.155,cream,.092);
  box(bed,0,.64,-2.39,1.78,1.23,.12,walnut,.045);
  for(let i=0;i<9;i++){
    const x=(i-4)*.189,h=.77+.196*cos(1.8*x);
    box(bed,x,.39+h/2,-2.295,.193,h,.152,tint('bedding',0x438079,.8),.085);
  }
  for(const side of [-1,1]){
    pillow(item(side<0?'pillow_1':'pillow_2',bed),side*.404,.735,-2.035,.774,.219,.534,cream,.79,side*.096);
    pillow(item(side<0?'pillow_3':'pillow_4',bed),side*.31,.697,-1.791,.526,.225,.436,side<0 ? 0xe58779 : 0xf0bc86,1.036,side*-.203);
  }
  pillow(item('pillow',bed),.015,.643,-1.556,.634,.179,.268,tint('bedding',0x376761,.65),.07,.054);

  // Sample across the mattress and let the top quilt bend down over the foot.
  // Rows are folded independently, so the stripe and the edge share the folds.
  const cover=item('quilt',bed);
  function quilt(t0,t1,height,color){
    const nx=lite?28:42,ny=max(1,Math.ceil((t1-t0)*(lite?24:38)));
    const geo=new THREE.PlaneGeometry(1,1,nx,ny);
    const a=geo.attributes.position;
    for(let i=0;i<=nx;i++) for(let j=0;j<=ny;j++){
      const u=2*i/nx-1, v=t0+(t1-t0)*j/ny;
      const bend=clamp((v-.751)/.069);
      const fall=clamp((v-.82)/.18);
      const crease=.009*sin(u*17+v*3)+.006*sin(23*u-6*v)+.004*cos(u*6+v*28);
      const x=.865*u+.016*sin(8*v)*pow(abs(u),4);
      const y=.59+.013*cos(u*4.5)-.047*pow(abs(u),10) + crease + height*cos(bend*PI/2)
        -.081*(1-cos(bend*PI/2))-.301*fall + .019*fall*sin(u*17);
      const z=-1.663+1.438*min(v,.751)/.751+.106*sin(bend*PI/2)
        + .025*sin(u*5)*(1-bend)+(.047*fall+2*crease+height)*bend;
      a.setXYZ(j*(nx+1)+i,x,y,z);
    }
    geo.computeVertexNormals();
    const o=part(cover,geo,color,0,0,0);
    return o;
  }
  const sheet=tint('bedding',0xeac0a3,1,.55);
  quilt(0,1,0,sheet);
  quilt(.049,.168,.022,0xf8d8b4);
  quilt(.537,.972,.023,tint('bedding',0x418576));
  quilt(.566,.58,.026,0xeab68a);
  quilt(.607,.616,.026,0xeab68a);
  quilt(.906,.916,.026,0xeab68a);
  quilt(.94,.951,.026,0xeab68a);
  for(const side of [-1,1]){
    const a=new THREE.PlaneGeometry(1,1,30,8);
    const pos=a.attributes.position;
    for(let i=0;i<pos.count;i++){
      const u=(.5+side*pos.getX(i)),v=.5-pos.getY(i);
      const x=.853+v*(.016+.01*sin(24*u));
      pos.setXYZ(i,side*x,.55-v*(.196+.01*sin(24*u)),-.25-1.38*u);
    }
    a.computeVertexNormals();
    part(cover,a,sheet,0,0,0);
  }
  for(let i=0;i<27;i++){
    const x=(i-13)*.063;
    rod(cover,[x,.244+.016*sin(18*x),-.056],[x+.012*sin(i),.186+.011*sin(18*x),-.052],.006,cream);
  }
  picture(item('picture',bed),-.375,2.06,-2.465,.67,.844);
  const sun=item('sunset',bed,.424,2.04,-2.457);
  box(sun,0,0,0,.664,.914,.044,walnut,.013);
  box(sun,0,0,.023,.627,.874,.01,cream);
  box(sun,0,0,.031,.55,.796,.01,0xffcf9d);
  disc(sun,0,.083,.042,.162,.008,0xe57856);
  for(let i=0;i<4;i++){
    const q=group(sun,0,-.27+i*.046,.053-i*.003);
    box(q,0,0,0,.552,.087,.005,i%2 ? 0xd87e5b : 0x36736d);
    q.rotation.z=.14*sin(i);
  }
  for(let i=-3;i<=3;i++){
    const a=i*.401;
    rod(sun,[.188*sin(a),.083+.188*cos(a),.043],[.25*sin(a),.083+.25*cos(a),.043],.009,0xb95945);
  }

  const windowWall=group(fixed,-2.99,0,1.22,PI/2);
  box(windowWall,0,1.721,.066,2.054,1.836,.075,cream,.022);
  part(windowWall,new THREE.PlaneGeometry(1.922,1.684),sky,0,1.72,.106);
  part(windowWall,new THREE.PlaneGeometry(1.922,1.684),stars,0,1.72,.108);
  for(const x of [-.97,-.317,.317,.97]) box(windowWall,x,1.72,.133,.044,1.706,.052,cream);
  for(const y of [.873,1.655,2.563]) box(windowWall,0,y,.133,1.948,.04,.057,cream);
  box(windowWall,0,.824,.115,2.13,.081,.248,cream,.014);
  rod(windowWall,[-1.165,2.723,.193],[1.165,2.723,.193],.021,metal,brass);
  for(const side of [-1,1]){
    oval(windowWall,side*1.169,2.723,.193,.083,.073,.077,gold,brass);
    const drape=item(side<0?'curtain_1':'curtain_2',windowWall);
    const curtain=new THREE.PlaneGeometry(1,1,32,22);
    const a=curtain.attributes.position;
    for(let i=0;i<a.count;i++){
      const u=a.getX(i),v=.5-a.getY(i);
      a.setXYZ(i,side*(.89+.099*sin(v*PI))+.508*u*(1-.48*sin(PI*v)),
        2.675-1.87*v+.015*v*sin(u*35),.181+.052*sin(u*29+v)+.018*v);
    }
    curtain.computeVertexNormals();
    part(drape,curtain,tint('curtains',0xd68370),0,0,0);
    for(let i=0;i<6;i++) {
      const ring=new THREE.TorusGeometry(.035,.007,5,14);
      part(drape,ring,gold,side*.89+(i-2.5)*.086,2.703,.194,brass).rotation.y=PI/2;
    }
    box(drape,side*.982,1.679,.244,.299,.094,.051,0xf8c098,.015);
  }
  const bench=item('bench',windowWall);
  if(legacy){
    box(bench,0,.21,.296,2.12,.416,.559,cream,.026);
  }else{
    box(bench,0,.21,.03,2.12,.416,.03,cream,.01);
    for(const y of [.027,.389])box(bench,0,y,.296,2.12,.05,.559,cream,.016);
    for(const x of [-1.03,-.335,.335,1.03])box(bench,x,.21,.296,.035,.36,.559,cream,.008);
  }
  for(let i=-1;i<=1;i++){
    const drawer=item('bench_drawer_'+(i+2),bench);
    drawerCase(drawer,i*.671,.218,.07,.57,.62,.30);
    box(drawer,i*.671,.218,.582,.63,.31,.021,wood,.01);
    box(drawer,i*.671,.218,.595,.597,.276,.009,weave);
    box(drawer,i*.671,.29,.612,.15,.032,.028,walnut,.012);
  }
  box(item('cushion',bench),0,.45,.312,2.14,.118,.569,0xf1b499,.045);
  pillow(item('green_pillow',bench),.656,.632,.28,.361,.173,.366,0x4b8579,1.081,-.315);
  pillow(item('ivory_pillow',bench),-.65,.643,.28,.395,.174,.399,0xf7e3bf,1.136,.284);
  flowers(item('window_plant',windowWall),.536,.866,.151,.664,true);

  // Books and keepsakes on a floating shelf outside the walkable floor.
  const shelf=item('shelf',fixed,-2.985,1.54,-.936,PI/2);
  box(shelf,0,0,.117,1.226,.049,.247,wood,.012);
  for(const x of [-.416,.416]){
    rod(shelf,[x,-.24,.012],[x,-.022,.218],.013,metal,brass);
    rod(shelf,[x,-.24,.012],[x,-.014,.012],.012,metal,brass);
  }
  flowers(item('shelf_plant',shelf),.442,.022,.105,.864,true);
  for(let i=0;i<7;i++){
    const h=.287+.065*cos(6.42*i+1.38)+.027*sin(3.24*i);
    const x=-.16+i*.06, c=[moss,ink,shell,clay,walnut,cream,ink][i];
    const book=item('book_'+(i+1),shelf);
    box(book,x,.024+h/2,.128,.052,h,.174,c,.003);
    box(book,x,.079,.219,.052,.006,.004,gold);
    box(book,x,.064,.219,.052,.006,.004,gold);
    box(book,x,h-.022,.219,.037,.029,.004,c===cream ? clay : cream);
  }
  const bottle=item('vase',shelf,-.406,.026,.122);
  cylinder(bottle,0,.081,0,.095,.159,0xf1ba82,.069);
  cylinder(bottle,0,.185,0,.034,.053,0xf1ba82,.095);
  cylinder(bottle,0,.238,0,.031,.055,cream,.034);
  for(let i=0;i<5;i++){
    const x=.094*cos(i*2.2), y=.393+.021*i;
    rod(bottle,[0,.255,0],[x,y,.036*sin(i)],.003,wood);
    oval(bottle,x,y,.036*sin(i),.041,.084,.048,0xe8b674).rotation.z=-2*x;
  }

  // The hands run off the same local-time sample used by the decision loop.
  const clock=item('clock',fixed,2.98,1.952,-.984,-PI/2);
  disc(clock,0,0,.028,.289,.051,walnut);
  disc(clock,0,0,.057,.268,.016,gold,brass);
  disc(clock,0,0,.069,.251,.01,cream);
  for(let i=0;i<12;i++){
    const a=i*PI/6;
    box(clock,.215*sin(a),.215*cos(a),.077,.013,i%3 ? .027 : .047,.005,ink).rotation.z=-a;
  }
  disc(clock,0,0,.094,.016,.013,metal,brass);
  const hourHand=group(root,2.898,1.952,-.984,-PI/2);
  const minuteHand=group(root,2.892,1.952,-.984,-PI/2);
  box(hourHand,0,.052,0,.017,.149,.004,walnut);
  box(minuteHand,0,.075,0,.011,.217,.004,ink);
  pack(hourHand);
  pack(minuteHand);

  // Full-length arched glass and brass frame, viewed from the negative X side.
  function arch(width,height){
    const s=new THREE.Shape(),r=width/2;
    s.moveTo(-r,0);
    s.lineTo(r,0);
    s.lineTo(r,height-r);
    s.absarc(0,height-r,r,0,PI,false);
    s.lineTo(-r,0);
    return s;
  }
  const dressing=item('mirror',fixed,2.9,.065,.48,-PI/2);
  for(const [w,h,y,z,c] of [[1.13,2.197,-.05,-.042,walnut],[1.099,2.173,-.039,-.024,gold],
                             [1.059,2.133,-.017,-.011,metal]]) {
    part(dressing,new THREE.ExtrudeGeometry(arch(w,h),{depth:.008,bevelEnabled:false}),
      c,0,y,z,c===walnut?solid:brass);
  }
  mirror('Full length mirror',new THREE.ShapeGeometry(arch(1.02,2.10),30),2.9,.065,.48,-PI/2);

  // The vanity top remains clear at the phone, switch and lipstick anchors.
  function drawerCase(parent,x,y,back,front,w,h){
    if(legacy)return;
    const z=(back+front)/2,d=front-back;
    box(parent,x,y-h/2+.007,z,w,.014,d,wood);
    box(parent,x,y,back+.007,w,h,.014,wood);
    for(const side of [-1,1])box(parent,x+side*(w/2-.007),y,z,.014,h,d,wood);
  }
  const vanity=item('vanity',fixed,.15,0,-1.88);
  for(const x of [-.75,.75]) for(const z of [-.52,-.075]){
    cylinder(vanity,x,.327,z,.042,.654,walnut,.031);
    cylinder(vanity,x,.038,z,.039,.076,metal,.033,brass);
  }
  if(legacy){
    box(vanity,0,.659,-.29,1.563,.167,.55,walnut,.026);
  }else{
    box(vanity,0,.659,-.553,1.563,.167,.024,walnut,.008);
    box(vanity,0,.583,-.29,1.563,.015,.55,walnut,.007);
    for(const x of [-.771,-.256,.256,.771])box(vanity,x,.66,-.29,.014,.15,.55,walnut,.006);
  }
  for(let i=-1;i<=1;i++){
    const drawer=item('vanity_drawer_'+(i+2),vanity);
    drawerCase(drawer,.513*i,.66,-.525,-.039,.489,.136);
    box(drawer,.513*i,.66,-.017,.499,.148,.045,wood,.01);
    box(drawer,.513*i,.66,.007,.455,.115,.009,0xd9986d,.004);
    oval(drawer,.513*i,.66,.029,.078,.047,.064,gold,brass);
  }
  box(vanity,0,.752,-.298,1.65,.056,.596,cream,.021);
  box(vanity,0,.734,.001,1.591,.008,.004,metal,0,brass);

  const round=item('vanity_mirror',vanity);
  disc(round,0,1.432,-.529,.586,.076,walnut);
  disc(round,0,1.432,-.486,.563,.021,metal,brass);
  disc(round,0,1.432,-.469,.486,.018,gold,brass);
  mirror('Vanity mirror',new THREE.CircleGeometry(.465,72),.15,1.432,-2.335);
  for(let i=0;i<18;i++){
    const x=.526*sin(i*TAU/18),y=1.432+.526*cos(i*TAU/18);
    disc(round,x,y,-.455,.042,.04,walnut);
    oval(round,x,y,-.437,.07,.071,.072,cream,vanityGlow);
  }
  const toggle=group(root,-.54,.801,-1.96);
  toggle.name='Lamp switch';
  cylinder(vanity,-.69,.79,-.08,.046,.02,metal,.049,brass);
  box(toggle,0,.011,0,.046,.025,.057,cream,.005);

  flowers(item('flowers',vanity),-.675,.78,-.418,.763);
  const palette=item('palette',vanity);
  box(palette,-.486,.8,-.207,.139,.044,.118,ink,.01);
  for(let i=0;i<6;i++)
    cylinder(palette,-.531+(i%3)*.044,.826,-.228+Math.floor(i/3)*.044,.019,.009,
      [0xa15136,0xdb786e,0xf0baa0,0x893d56,0xea9a81,0xd67b63][i]);
  const compact=item('compact',vanity,.045,.78,-.294);
  cylinder(compact,0,.019,0,.068,.038,metal,.068,brass);
  cylinder(compact,0,.039,0,.058,.007,0xf5958b);
  disc(compact,0,.083,-.066,.069,.014,gold,brass).rotation.x=1.36;
  disc(compact,0,.083,-.057,.058,.01,0xdedfd1).rotation.x=1.36;
  const tray=item('tray',vanity);
  box(tray,.538,.793,-.284,.421,.026,.36,gold,.012,brass);
  box(tray,.538,.811,-.284,.402,.013,.343,0xd99078,.006);

  let perfume=0;
  for(const [x,z,c,h] of [[.417,-.361,0xed905f,.121],[.387,-.218,cream,.089],[.527,-.18,0xe4b16b,.109]]){
    const flask=item('perfume_'+(++perfume),vanity);
    box(flask,x,.82+h/2,z,.083,h,.075,c,.017);
    cylinder(flask,x,.838+h,z,.027,.036,metal,.024,brass);
    oval(flask,x,.862+h,z,.054,.043,.054,0xf0dcc7);
    box(flask,x,.826+h/2,z+.038,.052,.036,.003,cream);
  }
  const cup=item('cup',vanity);
  cylinder(cup,.634,.886,-.341,.072,.14,cream,.063);
  cylinder(cup,.634,.95,-.341,.072,.011,gold,.074,brass);
  for(let i=0;i<7;i++){
    const stem=item('brush_'+(i+1),vanity,.63,.91,-.34,i*.9);
    stem.rotateX(.23+i*.04);
    cylinder(stem,0,.087,0,.008,.174,i%2 ? clay : walnut);
    cylinder(stem,0,.175,0,.011,.054,gold,.009,brass);
    oval(stem,0,.213,0,.038,.056,.039,i%2 ? walnut : shell);
  }

  // An upright, flat-ended handle lets the hand close around the shaft
  // without passing through the vanity. Its bristle tip is 10 cm above centre.
  if(!legacy){
    const brush=item('brush',root,...catalog.brush.center);
    cylinder(brush,0,-.036,0,.008,.128,ink,.009);
    cylinder(brush,0,.042,0,.012,.034,gold,.008,brass);
    oval(brush,0,.076,0,.035,.048,.035,walnut);
  }
  // A separate, metrically registered paddle hairbrush, not a cosmetic
  // brush. Its back rests on the table and the teeth face local +Y.
  if(!legacy&&inventory){
    const paddle=item('hairbrush',root,...catalog.hairbrush.center);
    const shell=0x51313a,cushion=0x2a2933,pin=0x2b2530,tip=0xe0bdad;
    box(paddle,0,-.015,.043,.078,.016,.150,shell,.007);
    oval(paddle,0,-.008,.043,.076,.024,.144,shell);
    oval(paddle,0,.005,.044,.069,.012,.126,cushion);
    box(paddle,0,-.008,-.065,.023,.023,.105,shell,.009);
    box(paddle,0,-.006,-.067,.020,.015,.071,0x76515b,.006);
    for(let i=-3;i<=3;i++)for(let j=-6;j<=6;j++){
      const x=i*.009,z=.044+j*.0085;
      if((x/.031)**2+((z-.044)/.055)**2>.97)continue;
      cylinder(paddle,x,.014,z,.0012,.014,pin,.0017);
      oval(paddle,x,.021,z,.0038,.004,.0038,tip);
    }
    // A small recessed hanging eye, leaving the contact handle accessible.
    disc(paddle,0,-.008,-.111,.004,.0016,0x2c242b).rotation.x=-PI/2;
  }
  const lipstick=item('lipstick',root,.32,.78,-1.97);
  lipstick.name='Lipstick';
  cylinder(lipstick,0,.036,0,.014,.072,ink);
  cylinder(lipstick,0,.078,0,.013,.024,gold,.014,brass);
  cylinder(lipstick,0,.102,0,.01,.024,blush);
  oval(lipstick,0,.114,0,.02,.014,.02,blush).rotation.z=-.3;
  const pad=item('pad',root,.424,.818,-1.972);
  pad.name='Cotton pad';
  cylinder(item('pads',vanity),.274,.795,-.092,.035,.03,cream);
  cylinder(pad,0,0,0,.033,.013,cream);

  const closet=item('closet',fixed,1.96,0,-1.82);
  box(closet,0,1.189,-.62,1.85,2.378,.058,walnut,.012);
  for(const x of [-.893,.893]) box(closet,x,1.21,-.306,.064,2.416,.603,wood,.016);
  for(const [y,h,w] of [[.076,.146,1.84],[.436,.036,1.838],[1.928,.044,1.84],[2.385,.083,1.892]])
    box(closet,0,y,-.308,w,h,.624,wood,.011);
  box(closet,0,.28,-.303,legacy?1.796:.02,.265,.55,walnut,legacy ? .012 : .006);
  for(const x of [-.435,.435]){
    const drawer=item(x<0?'closet_drawer_1':'closet_drawer_2',closet);
    drawerCase(drawer,x,.28,-.575,-.059,.842,.24);
    box(drawer,x,.28,-.026,.849,.247,.066,0xd99662,.018);
    box(drawer,x,.28,.016,.206,.026,.039,gold,.009,brass);
    const bin=item(x<0?'bin_1':'bin_2',closet,x,1.953,-.28);
    box(bin,0,.164,0,.68,.328,.431,x<0 ? 0xb6ae8f : 0xd08f79,.024);
    box(bin,0,.319,0,.688,.051,.445,x<0 ? 0xcfbfa3 : 0xeaa38f,.012);
    box(bin,0,.164,.216,.153,.064,.013,cream,.006);
    box(bin,0,.164,.225,.112,.016,.008,walnut,.004);
  }
  // Two panels in separate tracks. The glazed side slides in front of the
  // cane side, so the wardrobe remains legible with its door closed.
  box(closet,.429,1.18,-.084,.867,1.445,.052,0xe1a571,.013);
  box(closet,.427,1.181,-.054,.751,1.32,.016,weave);
  box(closet,0,1.893,-.024,1.749,.023,.043,metal,0,brass);
  const door=group(root,1.96,0,-1.82);
  door.name='Sliding closet door';
  box(door,-.424,1.183,0,.772,1.34,.015,glass);
  for(const x of [-.849,0]) box(door,x,1.183,0,.06,1.432,.042,0xeab98c,.009);
  for(const y of [.491,1.87]) box(door,-.423,y,0,.875,.058,.042,0xeab98c,.008);
  for(const y of [1.045,1.255]) rod(door,[0,y,.017],[0,y,.042],.013,gold,brass);
  rod(door,[0,1.031,.042],[0,1.269,.042],.014,gold,brass);

  rod(closet,[-.873,1.801,-.28],[.869,1.801,-.28],.019,gold,brass);
  const originalRack=group(root),originalHangers=group(originalRack);
  const originalClothes={};
  let clothes=originalClothes,portraitRack,portraitClothes;
  for(const [i,[name,c]] of Object.entries(wardrobe).entries()){
    const {x,y,z,angle}=closetPose(name);
    const hanger=group(originalHangers,x,y,z,angle);
    line(hanger,[[0,-.015,0],[0,.044,0],[.027,.077,0],[.014,.105,0],
      [-.02,.103,0],[-.027,.07,0]],.005,gold,brass);
    for (const s of [-1,1]) rod(hanger,[0,0,0],[s*.191,-.067,0],.015,wood);
    rod(hanger,[-.191,-.067,0],[.191,-.067,0],.009,wood);
    const garment=group(originalRack,x,y,z,angle);
    garment.name='Outfit '+name;
    const shirt=new THREE.MeshStandardMaterial({color:c,roughness:.96});
    const trousers=new THREE.MeshStandardMaterial({color:[0x364158,0xb7a286,0x30304c][i],roughness:.96});
    clothes[name]={garment,shirt,trousers};
    const hem=[-.54,-.564,-.57][i];
    const a=new THREE.Shape();
    a.moveTo(-.066,-.026);
    a.quadraticCurveTo(0,-.145,.066,-.026);
    a.lineTo(.185,-.069); a.lineTo(.247,-.246); a.lineTo(.173,-.272);
    a.lineTo(.147,-.191); a.lineTo(.134,-.393); a.lineTo(.208,hem);
    a.quadraticCurveTo(0,hem-.025,-.208,hem);
    a.lineTo(-.134,-.393); a.lineTo(-.147,-.191); a.lineTo(-.173,-.272);
    a.lineTo(-.247,-.246); a.lineTo(-.185,-.069); a.lineTo(-.066,-.026);
    const cloth=new THREE.ExtrudeGeometry(a,{depth:.056,bevelSegments:2,bevelThickness:.013,bevelSize:.006});
    const pos=cloth.attributes.position;
    for(let j=0;j<pos.count;j++){
      const x=pos.getX(j), y=pos.getY(j);
      pos.setZ(j,pos.getZ(j)+(.011-.01*y)*sin(x*68+y*3));
    }
    cloth.computeVertexNormals();
    part(garment,cloth,shirt,0,0,-.027);
    box(garment,0,hem+.015,.012,.409,.024,.079,shirt,.011);
    line(garment,[[-.067,-.03,.034],[-.038,-.076,.045],[0,-.086,.04],
       [.038,-.076,.03],[.067,-.03,.035]],.009,cream);
    // Trouser legs doubled over the lower crossbar of the hanger.
    for(const s of [-1,1]){
      box(garment,s*.078,-.608,-.075,.153,.771,.065,trousers,.023);
      box(garment,s*.078,-.973,-.075,.154,.036,.077,trousers,.007);
    }
    pack(garment);
  }
  pack(originalHangers);

  function foldedSkirt(garment,color,trim,check){
    // A continuous flared panel gathered into the waistband.
    const columns=24;
    const cloth=new THREE.PlaneGeometry(1,1,columns,check?24:1);
    const p=cloth.attributes.position;
    for(let i=0;i<p.count;i++){
      const t=.5-p.getY(i),fold=(i%(columns+1))%2 ? 1 : -1;
      p.setXYZ(i,p.getX(i)*(.266+.124*t),-.257-.391*t,fold*(.002+.007*t));
    }
    // The pleats are symmetric. Mirror across X for the reverse winding
    // on the back so both faces follow exactly the same folds.
    for(const panel of [cloth,cloth.clone().scale(-1,1,1)]){
      panel.computeVertexNormals();
      const g=check?panel.toNonIndexed():panel;
      part(garment,g,color,0,0,-.014);
      if(!check)continue;
      const base=new THREE.Color(color),accent=new THREE.Color(trim);
      for(let n=0;n<g.attributes.color.count;n+=6){
        const cell=n/6,shade=cell%2+Math.floor(cell/columns)%2;
        const ink=base.clone().lerp(accent,shade*.37);
        for(let j=n;j<n+6;j++)ink.toArray(g.attributes.color.array,j*3);
      }
    }
    box(garment,0,-.262,-.014,.271,.026,.014,trim);
  }

  function foldedPattern(garment,pattern,trim){
    // Lightweight details on the front of the folded top, merged with
    // the garment below so each extra accent costs no new draw call.
    const band=(x,y,w,h,angle=0)=>box(garment,x,y,.031,w,h,.003,trim).rotation.z=angle;
    if(pattern==='stripe'){
      for(let i=0;i<3;i++)band(0,-.177-i*.042,.276,.017);
    }else if(pattern==='rib'){
      for(let i=-6;i<=6;i++)band(i*.02,-.219,.003,.127);
    }else if(pattern==='chevron'){
      for(const s of [-1,1])band(s*.068,-.203,.158,.025,s*.47);
    }else if(pattern==='fleck'){
      for(let i=0;i<9;i++)band(.113*sin(i*4),-.163-i*.013,.009,.009,PI/4);
    }else if(pattern==='piping'){
      for(const s of [-1,1])band(s*.132,-.216,.008,.13,s*.09);
    }else if(pattern==='arc'){
      line(garment,[[-.127,-.177,.031],[.018,-.252,.031],[.135,-.15,.031]],.008,trim);
    }
  }

  function buildPortraitRack(){
    portraitRack=group(root);
    portraitRack.name='Portrait wardrobe';
    portraitClothes={};
    for(const [name,[top,pants,trim]] of Object.entries(portrait)){
      const {x,y,z,angle}=closetPose(name);
      const id='outfit_'+name.toLowerCase();
      const railItem=movable(id,portraitRack);
      register(id);
      const hanger=group(railItem,x,y,z,angle);
      line(hanger,[[0,-.016,0],[0,.043,0],[.027,.077,0],[.015,.107,0],
        [-.02,.103,0],[-.027,.07,0]],.004,gold,brass);
      for(const s of [-1,1]) rod(hanger,[0,0,0],[s*.18,-.068,0],.011,wood);
      rod(hanger,[-.18,-.068,0],[.18,-.068,0],.006,walnut);
      pack(hanger);
      const garment=group(railItem,x,y,z,angle);
      garment.name='Outfit '+name;
      garment.scale.z=.30;
      const upperGarment=group(garment,0,0,0),lowerGarment=group(garment,0,0,0);
      upperGarment.name='Top of '+name;lowerGarment.name='Bottom of '+name;
      portraitClothes[name]={garment,upperGarment,lowerGarment};
      const {cut,leg:lower,pattern}=catalog[id].look??{};
      const shorts=lower==='shorts'||['Blush','Sport','Short','Studio'].includes(name);
      const long=cut==='sweater'||name==='Blush',onePiece=name==='Swim'||cut==='gymnastics';
      const tank=!long && cut!=='tee' && name!=='Sport' && name!=='Studio';
      const hem=long ? -.53 : cut==='crop' ? -.306 : tank ? -.389 : -.46;
      // Two side-by-side legs hang behind the front panel. Their outer
      // seams and cuffs stay visible even when the rack is viewed end-on.
      const ankle=shorts?-.653 : -.987;
      const width=name==='Pink' ? .175 : shorts ? .146 : .16;
      if(lower==='skirt')foldedSkirt(lowerGarment,pants,trim,pattern==='check');
      else if(!onePiece)for(const s of [-1,1]){
        const leg=group(lowerGarment,s*(width*.5+.004),-.074,-.014);
        const length=-ankle-.074;
        box(leg,0,-length*.5,0,width,length,.023,pants,.011);
        box(leg,0,-length+.014,0,width+.002,.029,.028,
          shorts?trim:new THREE.Color(pants).multiplyScalar(.82),.007);
        if(lower==='jeans'){
          box(leg,s*(width*.5-.009),-length*.5,0,.004,length-.05,.025,0xe2b16f);
        }else if(name==='Stripe'){
          for(let j=-4;j<=4;j++)box(leg,.017*j,-length*.5,0,.005,length-.046,.0245,0xc1cde0);
        }else if(name==='Berry'){
          box(leg,s*.016,-.51,.01,.118,.134,.018,0xdd9b9e,.011);
          box(leg,s*.016,-.452,.02,.126,.036,.012,0xf1bebe,.005);
        }else if(name==='Pink'||name==='Short'){
          for(let j=0;j<(shorts?2:6);j++){
            const mark=group(leg,.028*sin(j*4+s),-.377-.094*j,.012);
            box(mark,0,0,0,.045,.045,.004,trim).rotation.z=PI/4;
            box(mark,0,0,.003,.026,.026,.004,top).rotation.z=PI/4;
          }
        }
      }
      // A single, double-sided folded top with a curved neckline, sleeves
      // or straps and shallow ripples that also affect the shadows.
      const a=new THREE.Shape();
      a.moveTo(-.072,-.028);
      a.quadraticCurveTo(0,tank?-.21:-.128,.072,-.028);
      const outline=onePiece?
        [[.102,-.042],[.127,-.131],[.174,-.185],[.134,-.36],[.166,-.491],
         [.169,-.567],[.113,-.581],[.056,-.637]] : tank?
        [[.116,-.042],[.129,-.119],[.18,-.188],[.171,-.252],[.156,-.302],[.184,hem]]:
        [[.19,-.069],[.203,long?-.524:-.249],[.165,long?-.531:-.258],
         [.146,-.192],[.144,-.321],[.181,hem]];
      for(const [x,y] of outline)a.lineTo(x,y);
      const [bottomX,bottomY]=outline.at(-1);
      a.quadraticCurveTo(0,bottomY-.022,-bottomX,bottomY);
      for(let n=outline.length-2;n>=0;n--)a.lineTo(-outline[n][0],outline[n][1]);
      a.closePath();
      const cloth=new THREE.ExtrudeGeometry(a,{depth:.012,bevelSegments:1,bevelThickness:.004,bevelSize:.003});
      const pos=cloth.attributes.position;
      for(let j=0;j<pos.count;j++){
        pos.setZ(j,pos.getZ(j)+.004*sin(70*pos.getX(j)+4*pos.getY(j)));
      }
      cloth.computeVertexNormals();
      part(upperGarment,cloth,top,0,0,.009);
      line(upperGarment,[[-.071,-.031,.025],[0,tank?-.118:-.078,.025],[.071,-.031,.025]],.006,name==='Swim'?0x1a1b36:trim);
      if(pattern)foldedPattern(upperGarment,pattern,trim);
      if(onePiece){
        for(const s of [-1,1]){
          const binding=name==='Swim'?0x15162f:pants;
          line(upperGarment,[[0,-.36,.027],[s*.122,-.399,.026],[s*.157,-.47,.026]],.006,binding);
          line(upperGarment,[[0,-.36,-.004],[s*.07,-.385,-.015],[s*.053,-.494,-.016]],.01,binding);
        }
      }else box(upperGarment,0,hem-.003,.015,.368,.019,.031,trim,.007);
      if(long){
        for(const s of [-1,1])box(upperGarment,s*.184,-.514,.015,.048,.037,.032,trim,.008);
      }
      if(name==='Stripe'||name==='Swim'||name==='Sport'){
        const flowers=name==='Sport'?2:1;
        for(let j=0;j<flowers;j++){
          const motif=group(upperGarment,j ? .078 : -.091,name==='Stripe'?-.246:-.173,.03);
          for(let n=0;n<5;n++){
            const r=TAU*n/5;
            oval(motif,.023*sin(r),.023*cos(r),0,.029,.039,.006,trim).rotation.z=-r;
          }
          oval(motif,0,0,.002,.025,.025,.007,gold);
        }
      }
      pack(upperGarment);if(lowerGarment.children.length)pack(lowerGarment);
    }
  }

  function usePrivateWardrobe(model){
    const showPortrait=model==='Portrait';
    if(showPortrait&&!portraitRack)buildPortraitRack();
    originalRack.visible=!showPortrait;
    if(portraitRack)portraitRack.visible=showPortrait;
    clothes=showPortrait?portraitClothes:originalClothes;
    if(showPortrait)return;
    const colors={rose:[0xae3050,0xec9cbb],sage:[0xd59daa,0xe7dc87],indigo:[0xfaf7ee,0x587899]};
    for(const [name,[a,b]] of Object.entries(colors)){
      clothes[name].shirt.color.setHex(a);
      clothes[name].trousers.color.setHex(b);
      if(name==='rose') clothes[name].garment.scale.y=.86;
    }
  }

  // Four 25 cm rises, with rubber feet and a hinged work platform. Its
  // top surface is exactly one metre above the floor in the rest position.
  if(!legacy){
    const ladder=item('ladder',fixed,...catalog.ladder.center);
    for(const x of [-.165,.165]){
      for(const side of [-1,1]){
        rod(ladder,[x,-.48,.185*side],[x,.461,.026*side],.016,wood);
        cylinder(ladder,x,-.479,.185*side,.021,.042,ink,.024);
      }
      cylinder(ladder,x,.451,0,.026,.047,gold,.026,brass).rotation.z=PI/2;
    }
    for(let i=1;i<=4;i++){
      const z=i===4?0:.215-.042*i, y=i*.25-.5;
      box(ladder,0,y-.019,z,.344,.038,i===4?.266:.128,wood,.009);
      for(const sign of [-1,1])box(ladder,0,y-.001,z+.028*sign,.304,.002,.009,moss);
    }
    for(const side of [-1,1])rod(ladder,[.163*side,-.361,-.166],[-.163*side,.378,-.04],.007,metal,brass);

  }
  // A trailing plant and a strand of opal lights soften the back wall.
  flowers(item('closet_plant',closet),.526,2.427,-.315,1.052,true);
  const strand=[],lights=item('string_lights',fixed);
  for(let i=0;i<=28;i++){
    const t=i/28;
    const x=-2.904+5.815*t,y=2.735-.253*abs(sin(t*3*PI));
    const z=-2.319;
    strand.push([x,y,z]);
    if(x>1.96) continue;
    rod(lights,[x,y,z],[x,y-.045,z],.006,walnut);
    oval(lights,x,y-.064,z,.049,.061,.049,cream,stringGlow);
  }
  line(lights,strand,.005,walnut);
  if(!legacy&&inventory)buildCollegeInventory(catalog,root,{item,box,oval,cylinder,rod,line,part});
  // Extract all descendants before packing their supports. Accessories retain
  // their independent animation (hands, lights, door, switch, reflected view).
  for(const [id,node] of source) movable(id,root).attach(node);
  source.clear();
  for(const [id,item] of items){
    const {parts,pivot}=item;
    if(id!=='quilt')item.fabricCollider=authoredCollider(id,pivot,parts);
    pack(parts);
    register(id);
  }
  pack(fixed);
  pack(door);
  pack(toggle);
  items.get('clock').parts.add(hourHand,minuteHand);
  items.get('mirror').parts.add(mirrors[0]);
  items.get('vanity_mirror').parts.add(mirrors[1]);
  items.get('vanity').parts.add(toggle);
  items.get('closet').parts.add(door,originalRack);

  // Dynamic contact shade remains active in the small camera renderer.
  const contact=new THREE.MeshBasicMaterial({transparent:true,depthWrite:false,
    map:paint(64,64,ctx=>{
      const grad=ctx.createRadialGradient(32,32,0,32,32,32);
      grad.addColorStop(0,'#4926168c');
      grad.addColorStop(1,'#49261600');
      ctx.fillStyle=grad;ctx.fillRect(0,0,64,64);
    })});
  const shade=part(root,new THREE.PlaneGeometry(.84,.56),contact,0,.011,0);
  shade.rotation.x=-PI/2;

  const shadows=legacy?[]:['bed','bench','closet','vanity','mirror'].map(id=>{
    const [w,,d]=catalog[id].size;
    const shadow=part(root,new THREE.PlaneGeometry(1.5*w+.24,1.5*d+.24),contact,0,.01,0);
    shadow.rotation.x=-PI/2;
    return {shadow,pivot:items.get(id).pivot};
  });
  const ambient=new THREE.HemisphereLight(0xfffbef,0xffd8c0,1.45);
  const sunLight=new THREE.DirectionalLight(0xffdfb5,2.3);
  sunLight.name='window';
  sunLight.position.set(-4.82,4.78,3.24);
  sunLight.castShadow=!lite;
  Object.assign(sunLight.shadow.camera,{left:-4.4,right:4.4,bottom:-4.3,top:4.3,near:.5,far:15});
  sunLight.shadow.mapSize.set(1536,1536);
  sunLight.shadow.bias=-.00035;
  sunLight.shadow.normalBias=.012;
  // The wide, low-resolution legacy shadow has a 12 mm normal offset.
  // Tighten the live observer's contact shadow without changing film/lens
  // lighting or the geometry driving physical and tactile simulation.
  if(observerShadows){
    sunLight.shadow.mapSize.set(2048,2048);
    sunLight.shadow.bias=-.00008;
    sunLight.shadow.normalBias=.002;
  }
  const fill=new THREE.DirectionalLight(0xfff2df,.6);
  fill.position.set(1.62,2.3,3.51);
  root.add(ambient,sunLight,fill);
  const fixtures=[];
  const updateRing=buildRing(root,{part,cylinder,box,brass,pack});
  let totalBrightness=0;
  function fixture(key,base,brightness,radius,positions,bulbs){
    // Approximate the length of the strand with two pools of light. Its
    // visible bulbs share emission, even on the mobile camera renderer.
    const lights=positions.map(([x,y,z])=>{
      const light=new THREE.PointLight(base,0,radius,2);
      light.name=key;
      light.position.set(x,y,z);
      const mount=key==='vanity'?'vanity_mirror':key==='string'?'string_lights':null;
      (mount?items.get(mount).parts:root).add(light);
      return light;
    });
    if(bulbs) bulbs.name=key+' bulbs';
    fixtures.push({key,colorKey:key+'Color',base,brightness,lights,bulbs});
    totalBrightness+=brightness*lights.length;
  }
  fixture('ceiling',0xffb573,5.4,7,[[-.54,2.52,.36]]);
  const ceilingLight=fixtures[fixtures.length-1].lights[0];
  if(observerShadows){
    // Real ceiling light, not a bright invented fill. Its shadows are
    // especially useful when the window's contribution is weak at night.
    ceilingLight.shadow.mapSize.set(512,512);
    ceilingLight.shadow.camera.near=.05;
    ceilingLight.shadow.camera.far=7;
    ceilingLight.shadow.bias=-.00008;
    ceilingLight.shadow.normalBias=.002;
    ceilingLight.shadow.camera.updateProjectionMatrix();
  }
  // Only owner room/follow views enable the expensive fixture shadow.
  // A fallback observer may share the lightweight authority renderer:
  // temporarily enable its shadow pass and restore the eye/phone settings.
  function withObserverShadows(paint){
    if(!observerShadows)return paint();
    const map=renderer.shadowMap,enabled=map.enabled;
    const windowShadow=sunLight.castShadow,ceilingShadow=ceilingLight.castShadow;
    map.enabled=true;sunLight.castShadow=sunLight.intensity>0;
    ceilingLight.castShadow=ceilingLight.intensity>0;
    if(!enabled)map.needsUpdate=true;
    try{return paint()}finally{
      map.enabled=enabled;sunLight.castShadow=windowShadow;
      ceilingLight.castShadow=ceilingShadow;
    }
  }
  fixture('vanity',0xffc282,.85,4.8,[[.15,1.679,-2.148]],vanityGlow);
  fixture('string',0xffbd74,.128,2.65,[[-1.76,2.48,-2.11],[.86,2.48,-2.11]],stringGlow);

  const daylight=new THREE.Color(0xfff4ed),twilight=new THREE.Color(0x879bc9);
  const moon=new THREE.Color(0x7487bf),sunshine=new THREE.Color(0xfff2df);
  const white=new THREE.Color(0xffffff),dusk=new THREE.Color(0x2a3b66);
  const start=new THREE.Color(),end=new THREE.Color();
  const rugBase=new THREE.Color(0xf6e4c4);
  const empty={};
  function surfaces(room,target,f){
    for(const [key,finish] of finishes){
      const a=room[key] ?? 'original',b=target[key] ?? a;
      const blend=a===b?0:f;
      if(finish.a===a && finish.b===b && finish.blend===blend) continue;
      finish.a=a; finish.b=b; finish.blend=blend;
      // 'original' means the actual authored colour at each vertex. Blend
      // its weight separately from the new tint in linear RGB.
      const original=(a==='original'?1-blend:0)+(b==='original'?blend:0);
      start.set(a==='original'?0:a).lerp(end.set(b==='original'?0:b),blend);
      for(const {source,batch,offset,gain,coverage} of finish.ranges){
        const keep=1-coverage*(1-original);
        for(let i=0;i<source.length;i+=3){
          const scale=(source[i]+source[i+1]+source[i+2])*gain*coverage;
          batch.buffer.setXYZ((offset+i)/3,source[i]*keep+start.r*scale,
            source[i+1]*keep+start.g*scale,source[i+2]*keep+start.b*scale);
        }
        batch.dirty=true;
      }
    }
    for(const batch of editable){
      if(!batch.dirty) continue;
      const {buffer,start,end}=batch;
      if(!buffer.updateRanges.length) buffer.addUpdateRange(start,end-start);
      buffer.needsUpdate=true;
      batch.dirty=false;
    }
    // Keep the woven pattern and compensate for the cream background.
    const a=room.rug ?? 'original',b=target.rug ?? a;
    start.set(a==='original'?rugBase:a).lerp(end.set(b==='original'?rugBase:b),f);
    carpet.material.color.setRGB(start.r/rugBase.r,start.g/rugBase.g,start.b/rugBase.b);
  }

  function lighting(room,target,f,on,nextOn,day){
    let bounce=0;
    for(const {key,colorKey,base,brightness,lights,bulbs} of fixtures){
      const a=room[colorKey] ?? base;
      start.set(a).lerp(end.set(target[colorKey] ?? a),f);
      const level=room[key] ?? 70;
      const power=((on?level:0)*(1-f)+(nextOn?(target[key] ?? level):0)*f)/70;
      for(const light of lights){
        light.color.copy(start);
        light.intensity=brightness*power;
      }
      if(bulbs){
        bulbs.emissive.copy(start);
        bulbs.emissiveIntensity=2.15*power;
      }
      bounce+=brightness*lights.length*power*max(start.r,start.g,start.b);
    }
    const transmission=THREE.MathUtils.lerp(room.daylight ?? 100,target.daylight ?? room.daylight ?? 100,f)/100;
    const indirect=bounce/totalBrightness*(1-day*transmission);
    sky.color.copy(dusk).lerp(white,day).multiplyScalar(transmission);
    stars.opacity=(1-day)*transmission;
    ambient.color.copy(twilight).lerp(daylight,day*transmission);
    ambient.intensity=.18+(.60+day*.81)*transmission+.42*indirect;
    sunLight.intensity=(.55+day*1.52)*transmission;
    sunLight.color.copy(moon).lerp(sunshine,day);
    fill.intensity=(.17+day*.35)*transmission+.57*indirect;
  }
  const textiles=textileController(root,catalog,items);
  const quiltPhysics=quiltController(items.get('quilt').pivot,catalog,items);
  // Include the rendered quilt and its trim in the same probe search
  // as workshop panels without reparenting any of the original meshes.
  const bedding=items.get('quilt').pivot;
  bedding.traverse(o=>{if(o.isMesh)o.userData.textileId='quilt';});
  const textileSensors={
    traverseVisible(visit){
      bedding.traverseVisible(visit);
      textiles.layer.traverseVisible(visit);
    },
    padFeedback(state){
      // A yielded transaction can already have speculative holds and a
      // new sequence, while observation still refers to the old solve.
      if(!writing)return measuredPadFeedback(textiles.shop,state);
    },
    readings(){
      if(writing)return [];
      const sheet=quiltPhysics.sheet,shop=textiles.shop;
      const reading=(mesh,report)=>{
        const r=textileReading(mesh,report?.accepted===false?report:undefined);
        if(r)r.physicalLOD=roomTextileResolution(mesh);
        return r;
      };
      const quilt=sheet&&reading(sheet.mesh,sheet.integration);
      if(quilt){
        const asleep=!quiltPhysics.awake(),retained=asleep&&sheet.retainedSleep;
        if(retained)Object.assign(quilt,{contacts:Object.keys(retained.contacts??{}),supportEstimateN:retained.mechanics?.estimatedSupportN});
        Object.assign(quilt,{materialClock:quiltPhysics.materialClock,settled:asleep});
      }
      return [quilt,
        ...(shop?.meshes??[]).map(m=>reading(m,shop.observation.integration))].filter(Boolean);
    }
  };
  let writing=false,acceptedCaptureBoundary=null;
  function update(...args){
    if(writing)throw Error('Room transaction already in progress');
    return immediate(updateSteps(...args));
  }
  async function updateAsync(state,clock,body,authority,present,transport,acceptedPrefixFailure){
    if(writing)throw Error('Room transaction already in progress');
    writing=true;
    try{
      return await runScene(due=>updateSteps(state,clock,body,authority,due,transport),async event=>{
        // The generator is suspended after a jointly checkpointable
        // physical interval. This token expires before the next step.
        const boundary=event?.acceptedBoundary&&event.checkpoint?Object.freeze({checkpoint:event.checkpoint}):null;
        if(!boundary)return present?.(event);
        acceptedCaptureBoundary=boundary;
        try{return await present?.({...event,acceptedCaptureBoundary:boundary});}
        finally{acceptedCaptureBoundary=null;}
      });
    }catch(error){
      try{await acceptedPrefixFailure?.(error);}
      catch(issue){console.warn('Accepted room prefix not durably committed',issue.name);}
      textiles.invalidate();quiltPhysics.invalidate();
      throw error;
    }finally{writing=false;}
  }
  function* updateSteps(state,clock,body=null,authoritative=false,shouldYield,transport) {
    placeObjects(state.objects);
    const wall=typeof clock==='object'?clock.wall:undefined;
    // Both cloth consumers need the same solved pose within this tick.
    let pose;
    const sample=body?()=>pose??=body():null;
    let advanced=false;
    function* withSheet(advance){
      advanced=true;
      yield* quiltPhysics.updateSteps(state,sample,authoritative,wall,advance,shouldYield);
    }
    withSheet.mesh=()=>quiltPhysics.sheet?.mesh;withSheet.awake=()=>quiltPhysics.awake();
    yield* textiles.updateSteps(state,sample,authoritative,wall,withSheet,shouldYield,transport);
    if(!advanced){
      let solver;
      const get=()=>solver??=sceneSolver(pose,shouldYield,transport),advance=(...args)=>get()(...args);
      advance.batch=(...args)=>get().batch?.(...args);
      yield* withSheet(advance);
    }
    placePresentation(state);
  }
  // Install only the rigid scene. Studio restores textile history from its
  // accepted checkpoint instead of solving bedding or issuing receipts here.
  function prepareCapture(state){
    placeObjects(state.objects);
    placePresentation(state);
  }
  function placePresentation(state){
    updateRing(state.ringLight);
    for(const {shadow,pivot} of shadows){
      shadow.position.set(pivot.position.x,.010,pivot.position.z);
      shadow.rotation.z=pivot.rotation.y;
    }
    const t=state.progress ?? 0,action=state.action;
    const sliding=ease((t-.18)/.62);
    const amount=action==='open_closet'?sliding : action==='close_closet'?1-sliding :
      state.closetOpen ? 1 : 0;
    door.position.x=1.96+.815*(state.closetSlide??amount);
    const changing=action==='change' && !state.motor && Object.hasOwn(clothes,state.target);
    const worn=state.motor?.incoming||changing&&t>=.55?state.target:state.outfit;
    const individual=typeof worn==='string'&&worn.startsWith('Custom~')?worn.split('~').slice(1):null;
    for(const [name,{garment,upperGarment,lowerGarment}] of Object.entries(clothes)){
      if(upperGarment){upperGarment.visible=individual?.[0]!==name;lowerGarment.visible=individual?.[1]!==name;}
      garment.visible=name!==worn;
      if(!garment.visible)continue;
      // Return the previous outfit along its own slot, reversing the reach.
      const returning=changing && name===state.outfit && clothes===portraitClothes;
      const phase=returning ? .55-.245*clamp((t-.55)/.36) : changing&&name===state.target ? t : 0;
      const {x,y,z,angle}=closetPose(name,phase);
      garment.position.set(x,y,z);
      garment.rotation.y=angle;
      if(clothes===portraitClothes)garment.scale.z=.30+.70*ease((phase-.452)/.098);
    }
    // Legacy casts draw a separate hand prop. Contact tracks instead keep
    // one continuous mesh from rest through application and release.
    const handProp=!state.grip && t>=.25 && t<.80;
    items.get('lipstick').pivot.visible=!(handProp && action==='apply');
    items.get('pad').pivot.visible=!(handProp && action==='remove');
    blush.color.set((action==='apply'?state.target:state.makeup)==='berry'?0x9c1945:0xd94439);
    shade.visible=Number.isFinite(state.x) && Number.isFinite(state.z) && state.posture!=='lying';
    if(shade.visible){
      shade.position.set(state.x,.011,state.z);
      shade.rotation.z=state.yaw || 0;
    }

    const hour=Number.isFinite(state.hour)?state.hour:14;
    hourHand.rotation.z=-hour*PI/6;
    minuteHand.rotation.z=-(hour%1)*TAU;
    const day=ease((sin((hour-6)*PI/12)+.19)/.72);
    const lit=action==='switch_lamp' && t>.5 ? !state.lamp : state.lamp;
    const room=state.room ?? empty,styling=action==='style_room';
    const target=styling ? state.roomTarget ?? room : room;
    const nextLit=styling ? state.lampTarget ?? lit : lit;
    const blend=styling ? ease(t) : 0;
    toggle.rotation.x=THREE.MathUtils.lerp(lit ? .31 : -.31,nextLit ? .31 : -.31,blend);
    surfaces(room,target,blend);
    lighting(room,target,blend,lit,nextLit,day);
  }
  update({},0);
  function dispose(){
    root.removeFromParent();
    root.traverse(o=>{
      o.geometry?.dispose();
      o.material?.map?.dispose();
      o.material?.dispose();
    });
    sunLight.shadow.dispose();
    ceilingLight.shadow.dispose();
    mirrors.forEach(m=>m.dispose());
  }
  return {root, get writing(){return writing;}, get acceptedCaptureBoundary(){return acceptedCaptureBoundary;}, update, updateAsync, prepareCapture, dispose, mirrors, reflectionContext, usePrivateWardrobe,quiltPhysics,textiles,textileSensors,withObserverShadows,
    object:id=>items.get(id)?.pivot,
     contactShapes:state=>collisionShapes(catalog,state.objects||{}, {},items)};
}

// Dimensions in metres. Extension is measured above the collapsed stand on
// its current support. The two side trunnions keep the phone centred even
// with the diffuser aimed straight up or straight down.

const inch=.0254, collapsed=.20, rad=Math.PI/180;
const rise=light=>collapsed+inch*THREE.MathUtils.clamp(light.height,0,84);
const pitch=light=>-rad*THREE.MathUtils.clamp(light.tilt,-90,90);

export function ringPose(light){
  return {
    position:new THREE.Vector3(light.x,light.baseY+rise(light),light.z),
    quaternion:new THREE.Quaternion().setFromEuler(new THREE.Euler(pitch(light),light.pan*rad,0,'YXZ'))
  };
}

// Approximate warm white through daylight LEDs in linear RGB.
const warm=new THREE.Color(0xffaa58),neutral=new THREE.Color(0xffcea6),day=new THREE.Color(0xfcfdff);
function tone(out,temp){
  const k=THREE.MathUtils.clamp(temp,2700,6500);
  return k<4000 ? out.copy(warm).lerp(neutral,(k-2700)/1300)
                : out.copy(neutral).lerp(day,(k-4000)/2500);
}

function buildRing(parent,{part,cylinder,box,brass,pack}){
  const base=new THREE.Group(),mast=new THREE.Group(),yoke=new THREE.Group(),head=new THREE.Group();
  base.name='Ring light';
  mast.name='Telescoping column';
  yoke.name='Swivel';
  head.name='Phone mount';
  const graphite=0x2b3038,rubber=0x191b21,satin=0x50535d,gold=0xdbab73;
  // Batch each moving assembly before parenting it. Extension changes only
  // matrices, so the two mirror passes and camera share the same geometry.
  cylinder(base,0,.003,0,.094,.006,rubber,.093,undefined,48);
  cylinder(base,0,.010,0,.094,.010,graphite,.098,brass,48);
  cylinder(base,0,.015,0,.093,.002,gold,.095,brass,48);
  cylinder(base,0,.017,0,.086,.003,graphite,.093,brass,48);
  pack(base);

  // Nested aluminium sleeves and locking collars, authored at full travel.
  const travel=84*inch;
  for(let i=0;i<5;i++){
    const y=travel*i/5,h=travel/5,r=.017-i*.0022;
    cylinder(mast,0,y+h/2,0,r,h,graphite,r,brass);
    cylinder(mast,0,y+h-.017,0,r+.003,.034,rubber);
    cylinder(mast,0,y+h-.004,0,r+.0032,.004,gold,r+.0032,brass);
  }
  pack(mast);

  // The bottom crosspiece clears the path of the tilting ring at any angle.
  box(yoke,0,-.177,0,.368,.009,.016,graphite,.003,brass);
  for(const side of [-1,1]){
    box(yoke,side*.179,-.087,0,.010,.186,.016,graphite,.004,brass);
    cylinder(yoke,side*.177,0,0,.012,.019,satin,.012,brass).rotation.z=Math.PI/2;
    cylinder(yoke,side*.187,0,0,.008,.003,gold,.008,brass).rotation.z=Math.PI/2;
  }
  pack(yoke);

  const diffuser=new THREE.MeshStandardMaterial({name:'Ring diffuser',color:0xfffbf4,roughness:.44});
  const annulus=(profile,c,m)=>part(head,new THREE.LatheGeometry(
    profile.map(([r,z])=>new THREE.Vector2(r,z)),72),c,0,0,0,m).rotation.x=Math.PI/2;
  annulus([[.139,.008],[.139,-.006],[.144,-.011],[.165,-.011],
    [.170,-.006],[.170,.007],[.167,.009],[.139,.008]],graphite,brass);
  annulus([[.170,.005],[.1702,.006],[.1702,.007],[.169,.008]],gold,brass);
  annulus([[.168,.008],[.165,.012],[.143,.012],[.141,.008]],diffuser);
  // Rubber-lined spring jaws grip the handset by its short lower edges.
  // Keep both lenses and the display clear even for rear-camera capture.
  box(head,0,-.108,0,.012,.068,.012,satin,.003,brass);
  box(head,0,-.078,0,.077,.005,.013,rubber,.002);
  box(head,0,-.026,-.010,.085,.022,.008,graphite,.003,brass);
  for(const side of [-1,1]){
    box(head,.041*side,-.026,0,.007,.034,.019,rubber,.002);
    box(head,.043*side,-.026,-.003,.005,.03,.019,satin,.002,brass);
  }
  pack(head);

  const beam=new THREE.SpotLight(0xffffff,0,5.5,Math.PI*.38,.8,2);
  beam.name='Ring LED';
  beam.position.set(0,0,.024);
  beam.target.position.set(0,0,1);
  head.add(beam,beam.target);
  yoke.add(head);
  base.add(mast,yoke);
  parent.add(base);
  mast.position.y=.018;
  return light=>{
    base.visible=!!light; // Shutter recipes recorded before the stand was added.
    if(!light)return;
    base.position.set(light.x,light.baseY,light.z);
    mast.scale.y=Math.max(.001,rise(light)-collapsed+.005)/travel;
    yoke.position.y=rise(light);
    yoke.rotation.y=light.pan*rad;
    head.rotation.x=pitch(light);
    const power=light.on ? THREE.MathUtils.clamp(light.brightness,0,100)/100 : 0;
    tone(beam.color,light.kelvin);
    beam.intensity=3.2*power;
    diffuser.emissive.copy(beam.color);
    diffuser.emissiveIntensity=2.8*power;
  };
}

// Read the same accepted solve as the body report. The durable workshop
// packet is throttled and can otherwise lag the hand by several frames.
export function measuredPadFeedback(shop,state) {
  const obs=shop?.observation;
  if(!obs||obs.failed||obs.integration?.accepted===false||
     shop.epoch!==state.textiles?.epoch||obs.op!==(state.actionId||''))return;
  const readings={};
  for(const side of ['left','right']){
    const touch=obs.touches?.[side],hold=shop.holds?.[side];
    const event=shop.events?.find(e=>e.seq===shop.seq&&e.hand===side&&
      (e.kind==='lost contact'||e.kind==='released'));
    if(!touch&&!event)continue;
    const id=touch?.id??event.id;
    readings[side]={id,held:hold?.id===id,lost:touch?.lost===true||event?.kind==='lost contact',
      gap:touch?.gap??event?.gapM,slipM:touch?.slipM};
  }
  return {op:obs.op,epoch:shop.epoch,sequence:shop.seq,readings};
}
