// Offline shutter replay for the private renderer. No WebGL context, Android
// framebuffer, chat history, or browser storage participates in the export.
import * as T from 'three';
import {GLTFLoader} from 'three/addons/loaders/GLTFLoader.js';
import {buildBody} from './body.js';
import {buildBedroom} from './bedroom.js';
import {setLens} from './optics.js';
import {captureViewBuffers,observerCutawayMask,withObserverCutaway} from './view_capture.js';

async function loadCast(body,room,job,load) {
  const digest=job.portraitDigest;
  if(digest){
    // Includes executable rig code. Verify the exact release that was in
    // use at shutter time before expanding or importing any of its contents.
    const raw=await load('/model/portrait.gz');
    const bytes=new Uint8Array(await crypto.subtle.digest('SHA-256',raw));
    if(Array.from(bytes,x=>x.toString(16).padStart(2,'0')).join('')!==digest)
      throw Error('Portrait release differs from capture');
    const stream=new Blob([raw]).stream().pipeThrough(new DecompressionStream('gzip'));
    const pack=await new Response(stream).arrayBuffer();
    const header=new DataView(pack);
    const m=12+header.getUint32(0,true),p=m+header.getUint32(4,true);
    if(p+header.getUint32(8,true)!==pack.byteLength) throw Error('Incomplete Portrait release');
    const script=URL.createObjectURL(new Blob([pack.slice(p)],{type:'text/javascript'}));
    try {
      const [gltf,kit]=await Promise.all([new GLTFLoader().parseAsync(pack.slice(12,m),''),import(script)]);
      // Offline scene replay retains the original authored vertex buffers.
      // Native Cycles applies the approved frozen pigment, never a second preview dye.
      await body.loadPortrait(gltf,pack.slice(m,p),{...kit,roomHairPaletteProfile:null});
      room.usePrivateWardrobe('Portrait');
    } finally { URL.revokeObjectURL(script) }
  } else if(job.state.portrait) {
    throw Error('Missing captured Portrait release');
  } else if(job.models?.includes(job.state.outfit)) {
    const name=job.state.outfit;
    if(!/^[A-Za-z0-9_-]+$/.test(name)) throw Error('Invalid wardrobe key');
    if(!await body.loadModel(await load('/model/'+name+'.glb'))) throw Error('Missing cast');
    room.usePrivateWardrobe();
  }
}

// One LE length, UTF-8 metadata, then the referenced binary spans. Blob
// snapshots typed arrays synchronously so the next frame can reuse them.
class Packet {
  chunks=[];
  size=0;
  put(value){
    const n=value instanceof Blob?value.size:value.byteLength;
    const span=[this.size,n];
    this.chunks.push(value);
    this.size+=n;
    return span;
  }
  finish(meta){
    const json=new TextEncoder().encode(JSON.stringify(meta));
    const head=new DataView(new ArrayBuffer(4));
    head.setUint32(0,json.byteLength,true);
    return new Blob([head,json,...this.chunks],{type:'application/octet-stream'});
  }
}

// Convert normalized integer and interleaved GLB attributes into linear
// values. Ignore a fourth color channel, never surplus components in stride.
function vector(attr,width){
  if(!attr) return;
  if(attr.array instanceof Float32Array && !attr.isInterleavedBufferAttribute &&
      attr.itemSize===width && !attr.normalized) return attr.array;
  const result=new Float32Array(width*attr.count);
  for(let i=0,j=0;i<attr.count;i++){
    result[j++]=attr.getX(i);
    result[j++]=attr.getY(i);
    if(width===3)result[j++]=attr.getZ(i);
  }
  return result;
}

function morphed(mesh,key){
  const g=mesh.geometry, attr=g.attributes[key];
  if(!attr)return;
  const base=vector(attr,3);
  const targets=g.morphAttributes[key] || [];
  let output=base;
  for(let j=0;j<targets.length;j++){
    const w=mesh.morphTargetInfluences[j];
    if(!w)continue;
    if(output===base)output=base.slice();
    const data=vector(targets[j],3);
    for(let i=0;i<base.length;i++)output[i]+=w*(g.morphTargetsRelative?data[i]:data[i]-base[i]);
  }
  return output;
}

export function bakeVertices(mesh){
  // Mechanics has already updated the source positions and normals. Apply
  // face/eyelid morphs, then the same weighted bind-space transforms as the
  // vertex shader. Keep local coordinates so matrixWorld applies exactly once.
  const position=morphed(mesh,'position'),normal=morphed(mesh,'normal');
  if(!mesh.isSkinnedMesh)return {position,normal};
  const {skinIndex,skinWeight}=mesh.geometry.attributes;
  const {bones,boneInverses}=mesh.skeleton;
  const transforms=bones.map((bone,i)=>new T.Matrix4().multiplyMatrices(
    mesh.bindMatrixInverse,bone.matrixWorld).multiply(boneInverses[i]).multiply(mesh.bindMatrix).elements);
  const p=new Float32Array(position.length),n=normal && new Float32Array(normal.length);
  for(let i=0,j=0;i<skinIndex.count;i++,j+=3){
    const x=position[j],y=position[j+1],z=position[j+2];
    const a=normal?.[j],b=normal?.[j+1],c=normal?.[j+2];
    let px=0,py=0,pz=0,nx=0,ny=0,nz=0;
    for(let k=0;k<4;k++){
      const w=skinWeight.getComponent(i,k);
      if(!w)continue;
      const m=transforms[skinIndex.getComponent(i,k)];
      px+=w*(m[0]*x+m[4]*y+m[8]*z+m[12]);
      py+=w*(m[1]*x+m[5]*y+m[9]*z+m[13]);
      pz+=w*(m[2]*x+m[6]*y+m[10]*z+m[14]);
      if(n){
        nx+=w*(m[0]*a+m[4]*b+m[8]*c);
        ny+=w*(m[1]*a+m[5]*b+m[9]*c);
        nz+=w*(m[2]*a+m[6]*b+m[10]*c);
      }
    }
    p[j]=px;p[j+1]=py;p[j+2]=pz;
    if(n){
      const length=Math.hypot(nx,ny,nz)||1;
      n[j]=nx/length;n[j+1]=ny/length;n[j+2]=nz/length;
    }
  }
  return {position:p,normal:n};
}

async function png(image){
  // Keep the native scan order. The offline importer uses flipY to
  // distinguish top-origin glTF UVs from the room's canvas coordinates.
  let canvas=image;
  if(!image.toBlob){
    canvas=document.createElement('canvas');
    canvas.width=image.width;canvas.height=image.height;
    canvas.getContext('2d').drawImage(image,0,0);
  }
  return new Promise((resolve,reject)=>canvas.toBlob(
    blob=>blob?resolve(blob):reject(Error('Texture encoding failed')),'image/png'));
}

export function inventory(scene,body,room){
  const parts=[],lights=[],grooms=new Map();
  // The walls and ceiling in the cutaway bedroom are deliberately grouped
  // with the mapped floorboards, outside the directional shadow caster set.
  const shell=room.root.children.find(g=>g.isGroup && g.children.some(m=>m.material?.name==='Rug'));
  scene.traverseVisible(o=>{
    if(o.isLight){lights.push(o);return}
    if(!o.isMesh || o===body.screen)return;
    // Omit the painted transparent contact shadow. Rays reproduce the
    // occlusion directly, including in both mirrors.
    if(o.parent===room.root && o.material.isMeshBasicMaterial && o.material.transparent)return;
    const labels=[];
    let character=false,phone=false,system='';
    for(let parent=o;parent;parent=parent.parent){
      if(parent===body.root)character=true;
      if(parent===body.phone)phone=true;
      system||=parent.userData.system;
      const name=parent===shell?'Architecture':parent.name;
      if(name)labels.unshift(name);
      if(parent.userData.system && parent.userData.system!==name)labels.unshift(parent.userData.system);
    }
    // The fine lengths are GPU instances, not triangles in the room.
    // Their position attribute is the flat shader template shared by all
    // strands. Attach the recipes only to the *visible* solver ribbons.
    if(character&&!phone&&o.geometry.isInstancedBufferGeometry&&o.geometry.attributes.guide24){
      const layer=/^Silk fibres · (HairCommon|HairLoose|HairBraid)$/.exec(o.name)?.[1];
      if(layer&&o.material.visible)grooms.set(layer,o);
      return;
    }
    const groups=Array.isArray(o.material)?o.geometry.groups:[null];
    for(const group of groups){
      const mat=group?o.material[group.materialIndex]:o.material;
      if(!mat.visible || mat.opacity===0)continue;
      parts.push({id:parts.length,mesh:o,name:labels.join('/'),character:character&&!phone,
        system:character&&!phone ? system||'' : '',mat,group});
    }
  });
  for(const part of parts){
    if(part.character&&grooms.has(part.system)){
      part.groom=grooms.get(part.system);
      grooms.delete(part.system);
    }
  }
  return {parts,lights,workshop:room.textiles?.layer};
}

// Mechanics can write directly into plain mesh buffers on Portrait systems.
// The rest of the scene uses Three's normal buffer invalidation contract,
// including changes to interleaved attributes and replacement buffers.
export function geometryChanged(part){
  const {mesh,system}=part;
  if(system||mesh.isSkinnedMesh||mesh.morphTargetInfluences)return true;
  const {position,normal}=mesh.geometry.attributes;
  const pv=position.data?.version??position.version;
  const nv=normal?.data?.version??normal?.version;
  if(position===part.pos && normal===part.norm && part.pv===pv && part.nv===nv &&
     part.points===position.array && part.normals===normal?.array)return false;
  Object.assign(part,{pos:position,norm:normal,pv,nv,points:position.array,normals:normal?.array});
  return true;
}

function lightInfo(light){
  const point=o=>o.getWorldPosition(new T.Vector3()).toArray();
  return {type:light.type,name:light.name,position:point(light),
    target:light.target?point(light.target):[0,0,0],
    ...(light.isSpotLight?{angle:light.angle,penumbra:light.penumbra}:{}),
    color:light.color.toArray(),intensity:light.intensity};
}

// Cycles retains the first frame's topology. Give each pattern face its
// own three corners so opening and closing a contact seam can never bring
// a discarded interior panel back in a later frame. Keep UVs in pattern
// order and collapse only the unused face slots in this fixed-size stream.
export function garmentCorners(g,values,width,positions=false){
  const pattern=g.userData.garmentPattern;
  if(!pattern||!values)return values;
  const output=new Float32Array(pattern.length*width);
  const map=positions&&g.userData.sourceTriangles;
  let active=0;
  for(let i=0;i<pattern.length;i+=3){
    const present=!map||active<g.index.count/3&&map[active]===i/3;
    if(present)active++;
    for(let k=0;k<3;k++){
      const from=pattern[present?i+k:i]*width,to=(i+k)*width;
      for(let j=0;j<width;j++)output[to+j]=values[from+j];
    }
  }
  return output;
}

// A video keyframe fixes the UVs, shading and vertex order at every pattern
// corner. Later frames need only one position and normal per solver vertex.
// Send the sparse set of hidden triangles separately so reopening a seam
// restores its original normals and vertex order without a topology change.
function packPattern(packet,item,part,position,normal,index,video){
  const g=part.mesh.geometry,{garmentPattern:pattern,sourceTriangles:visible}=g.userData;
  if(!pattern)return false;
  const vertices=position.length/3;
  if(!index){
    if(!part.mat.map && visible)item.rest=packet.put(garmentCorners(g,position,3));
    if(video && pattern.length>vertices){
      part.pattern=new Uint32Array(pattern);
      item.pattern=packet.put(part.pattern);
      item.patternVertices=part.patternVertices=vertices;
    }
    return false;
  }
  if(!part.pattern || vertices!==part.patternVertices || pattern.length!==part.pattern.length)return false;
  for(let i=0;i<pattern.length;i++)if(part.pattern[i]!==pattern[i])return false;
  if(visible && g.index.count<pattern.length){
    const count=g.index.count/3,hidden=new Uint32Array(pattern.length/3-count);
    let active=0;
    for(let i=0;i<pattern.length/3;i++){
      if(active<count && visible[active]===i)active++;
      else hidden[i-active]=i;
    }
    if(active!==count)return false;
    item.collapsed=packet.put(hidden);
  }
  item.compact=true;
  item.position=packet.put(position);
  if(normal)item.normal=packet.put(normal);
  return true;
}

// Material-only brightness response of the authored ribbon optical shader.
// Its crown response and broad side-scattering gain are relative, not blonde
// pigment. Do not bake the viewport's painted cast shadows, direct light
// color, tone mapping or roomHairTint into the ray-traced material.
export function fibreOptics(part,positions){
  const {mesh}=part,profile=mesh.geometry.userData.roomFibreOptics;
  const strand=mesh.geometry.attributes.strandLine;
  if(!profile||profile.profile!=='strand-response-v1'||!strand||strand.count!==positions.length/3)return null;
  const gain=new Float32Array(strand.count),mask=new Float32Array(strand.count);
  const p=new T.Vector3();
  const transform=profile.headInverse.clone().multiply(mesh.matrixWorld);
  const l=profile.localLight;
  function ease(a,b,x){const q=Math.min(1,Math.max(0,(x-a)/(b-a)));return q*q*(3-2*q)}
  for(let i=0;i<strand.count;i++){
    const fibre=strand.getW(i)>=.5;
    if(!fibre){gain[i]=1;continue}
    mask[i]=1;p.fromArray(positions,i*3).applyMatrix4(transform);
    const top=ease(636,660,p.y);
    // Scalar luminance of the authored optical tint; leave pigment chroma
    // intact. Side lobe is the positive cylindrical response, not shadow.
    const crown=.2126*(1.02+.82*top)+.7152*(.98+.83*top)+.0722*(.90+.85*top);
    const side=ease(8,30,Math.abs(p.x));
    const near=ease(.06,.66,Math.sign(p.x)*l.x);
    const rake=1.-ease(.29,.70,l.y);
    const hollow=ease(530,576,p.y)*(1.-ease(613,651,p.y));
    const edge=side*(.36+.64*near)*(.75+.25*ease(7,28,p.z));
    gain[i]=Math.max(1,crown*(1.+rake*edge*(.83+1.18*hollow)));
  }
  return {profile:profile.profile,gain,mask};
}

export async function encode(index,camera,focus,cast,lens,pose,reflectedPoses,refinement){
  const packet=new Packet(),maps=new Map(),textures=[],meshes=[];
  // Only rebuild the workshop inventory on a topology/material change.
  // Keep stable IDs and delta compression for the enrolled body and room.
  const layer=cast.workshop;
  let replaceTextiles=false;
  if(layer){
    const members=[];layer.traverseVisible(o=>{if(o.isMesh)members.push(o)});
    const signature=members.map(o=>o.uuid).join('/');
    replaceTextiles=!!index&&signature!==cast.workshopKey;
    if(!index||replaceTextiles){
      cast.parts=cast.parts.filter(p=>!p.mesh.userData.workshop);
      members.forEach((mesh,i)=>cast.parts.push({id:'workshop-'+i,mesh,mat:mesh.material,name:'Workroom/'+mesh.name,system:'',group:null,character:false}));
      cast.workshopKey=signature;
    }
  }
  const lights=cast.lights.map(lightInfo);
  let bakedMesh,baked;
  for(const part of cast.parts){
    const {id,mesh,mat,group}=part;
    const deform=geometryChanged(part)||!!mesh.geometry.userData.garmentPattern;
    if(index && !deform && part.previous.equals(mesh.matrixWorld))continue;
    const item={id,name:part.name,matrix:mesh.matrixWorld.toArray()};
    (part.previous??=new T.Matrix4()).copy(mesh.matrixWorld);
    meshes.push(item);
    if(!index||deform){
      // Adjacent material groups on one mesh share all skinning and morphs.
      if(mesh!==bakedMesh){
        bakedMesh=mesh;
        // Mesh identity is meaningful only inside this immutable mount.
        baked=cast.ownerBuffers?.get(mesh);
        if(!baked){
          baked=bakeVertices(mesh);
          cast.ownerBuffers?.set(mesh,baked);
        }
      }
      const {position,normal}=baked;
      if(!index&&part.character){
        const optics=fibreOptics(part,position);
        if(optics)item.hairOptics={profile:optics.profile,gain:packet.put(optics.gain),mask:packet.put(optics.mask)};
      }
      if(!packPattern(packet,item,part,position,normal,index,cast.video)){
        item.position=packet.put(garmentCorners(mesh.geometry,position,3,true));
        if(normal)item.normal=packet.put(garmentCorners(mesh.geometry,normal,3));
      }
    }
    if(part.groom){
      // Ribbons and the solver use the same model-local coordinates. Only
      // the transform to head space changes after the first frame.
      const {geometry,material}=part.groom;
      item.toHead=material.uniforms.toHead24.value.toArray();
      if(!index){
        const {position,guide24,variation24,pigment24}=geometry.attributes;
        item.strands={points:position.count/2,guide:packet.put(guide24.array),
          variation:packet.put(variation24.array),pigment:packet.put(pigment24.array)};
      }
    }
    if(index&&!(replaceTextiles&&mesh.userData.workshop))continue;
    const g=mesh.geometry,{uv,color}=g.attributes;
    if(uv){
      const values=garmentCorners(g,vector(uv,2),2);
      item.uv=packet.put(mesh.userData.workshop&&mat.map?values.map((v,i)=>v*(i%2?mat.map.repeat.y:mat.map.repeat.x)):values);
    }
    if(mat.vertexColors && color)item.color=packet.put(garmentCorners(g,vector(g.attributes.roomEnamel??color,3),3));
    if(!g.userData.garmentPattern && (group || g.index)){
      const start=group?.start??0,count=group?.count??g.index.count;
      const indices=new Uint32Array(count);
      for(let j=0;j<count;j++) indices[j]=g.index?g.index.getX(start+j):start+j;
      item.index=packet.put(indices);
    }
    const texture=mat.map;
    if(texture && !maps.has(texture)){
      const key=maps.size;
      maps.set(texture,key);
      textures.push({id:key,data:packet.put(await png(texture.image)),flipY:texture.flipY});
    }
    // The preview blends unlit hairline strips. In Cycles these are
    // translucent hair, not small lights floating over the forehead.
    const hairline=part.character&&mesh.parent?.name==='Expression'&&mesh.name==='Crown detail';
    item.material={name:mat.name,color:mat.color?.toArray()??[1,1,1],
      emissive:mat.emissive?.clone().multiplyScalar(mat.emissiveIntensity).toArray()??[0,0,0],
      roughness:mat.roughness??.75,metalness:mat.metalness??0,opacity:mat.opacity,
      map:maps.get(texture)??null,mirror:!!mesh.isReflector,unlit:!hairline&&!!mat.isMeshBasicMaterial,
      character:part.character,system:hairline?'HairCommon':part.system,transparent:!!mat.transparent,alphaTest:mat.alphaTest??0,
      side:mat.side===T.BackSide?'back':mat.side===T.DoubleSide?'double':'front'};
  }
  return packet.finish({index,...(refinement?{refinement}:{}),camera:{lens,matrix:camera.matrixWorld.toArray(),fov:camera.fov,
    near:camera.near,far:camera.far,focus},lights,meshes,textures,...(replaceTextiles?{replaceTextiles:true}:{}),...(pose?{pose}:{}),...(reflectedPoses?.length?{reflectedPoses}:{})});
}

export function projectPose(points,camera,width,height){
  camera.updateMatrixWorld(true);
  const joints={};
  for(const [name,coords] of Object.entries(points)){
    if(!Array.isArray(coords)||coords.length!==3||!coords.every(Number.isFinite))continue;
    const point=new T.Vector3(...coords),view=point.clone().applyMatrix4(camera.matrixWorldInverse);
    const ndc=point.clone().project(camera);
    const xy=[(ndc.x+1)*width/2,(1-ndc.y)*height/2];
    if(!xy.every(Number.isFinite))continue;
    joints[name]={world:coords,pixel:xy,inFrame:view.z<0&&ndc.z>=-1&&ndc.z<=1&&xy[0]>=0&&xy[0]<width&&xy[1]>=0&&xy[1]<height,distanceMetres:point.distanceTo(camera.getWorldPosition(new T.Vector3()))};
  }
  return joints;
}

export function projectReflections(points,camera,mirrors,width,height){
  const eye=camera.getWorldPosition(new T.Vector3()),result=[];
  for(const mesh of new Set(mirrors)){
    const origin=mesh.getWorldPosition(new T.Vector3());
    const normal=new T.Vector3(0,0,1).applyQuaternion(mesh.getWorldQuaternion(new T.Quaternion()));
    const side=eye.clone().sub(origin).dot(normal);
    const virtual={};
    for(const [name,coords] of Object.entries(points)){
      const point=new T.Vector3(...coords),dist=point.clone().sub(origin).dot(normal);
      if(dist*side<=0)continue;
      virtual[name]=point.addScaledVector(normal,-2*dist).toArray();
    }
    const projected=projectPose(virtual,camera,width,height);
    for(const [name,joint] of Object.entries(projected)){
      if(!joint.inFrame)continue;
      const ray=new T.Raycaster(eye,new T.Vector3(...virtual[name]).sub(eye).normalize());
      joint.inFrame=ray.intersectObject(mesh,false).length>0;
    }
    if(Object.values(projected).some(j=>j.inFrame)){
      result.push({mirror:mesh.name||'Reflector',joints:projected});
    }
  }
  return result;
}

export async function createStudio(job,load,{nativeContact=null,retainStill=null,warmOwner=false}={}){
  if(!Number.isSafeInteger(job.frames)||job.frames<1||!Number.isFinite(job.fps)||job.fps<=0 ||
     !(warmOwner?['room','follow','eyes','phone','front','rear']:job.capturePhysical&&job.variant==='view-capture'?['room','follow','eyes','phone']:['front','rear']).includes(job.lens)||!Number.isFinite(job.state?.clock))throw Error('Invalid shutter');
  job=structuredClone(job);
  const aspect=Number.isFinite(job.width)&&Number.isFinite(job.height)&&job.width>0&&job.height>0?job.width/job.height:9/16;
  const scene=new T.Scene(),camera=new T.PerspectiveCamera(83,aspect,.012,35);
  // Earlier shutter recipes predate the stepladder, brush and removable
  // drawers. Recreate their recorded room even after a live upgrade.
  const renderer=job.rawReplay?new T.WebGLRenderer({antialias:false,alpha:false}):null;
  if(renderer)scene.background=new T.Color(0x35292a);
  const room=buildBedroom(scene,renderer||{shadowMap:{},domElement:{dataset:{}}},{legacy:!job.state.objects,inventory:job.state.roomInventoryVersion==='college-v1'});
  const body=buildBody(scene,{nativeContact,capture:!!job.capturePhysical});
  // The live checkpoint traverses the actual eye and phone cameras. Attach
  // matching children before enrolling the private rig, in the same order.
  let replay;
  if(job.capturePhysical){
    body.eyes.add(new T.PerspectiveCamera(79,1,.045,40));
    body.phone.add(new T.PerspectiveCamera(83,9/16,.012,35));
    const {captureReplay}=await import('./capture_replay.js');
    replay=captureReplay({job,body,room,load});
  }
  await loadCast(body,room,job,load);
  if(job.timeline && job.timeline.length!==job.frames)throw Error('Incomplete recorded timeline');
  const state={...job.state,...(!job.timeline?{action:'photo',progress:1}:{}),lens:job.lens,
    captureKind:job.frames>1||job.state.captureKind==='video'?'video':'photo'};
  // Legacy recipes use timeline replay. Geometry deltas are relative
  // to the previous packet sent to Cycles, including across skipped frames.
  const rays=new Map((job.traceIndices??[]).map((frame,ordinal)=>[frame,ordinal]));
  let cast,next=0,busy=false,mounted=false,ownerProof=null;
  let mount=job.capturePhysical;
  // All cached vertex buffers belong to one restored shutter, one
  // refinement state and one mesh. A camera change affects projection only.
  let ownerBuffers=new WeakMap(),ownerUses=0;
  return {
    async warm(){
      if(!warmOwner||mounted||busy)throw Error('Invalid owner source mount');
      busy=true;
      try{await replay(0,{retainedOnly:true});scene.updateMatrixWorld(true);mounted=true;}
      finally{busy=false;}
    },
    async remount(manifest){
      if(!warmOwner||!mounted||busy)throw Error('Owner source unavailable');
      busy=true;
      try{
        await replay(0,{retainedOnly:true,ownerManifest:manifest});
        scene.updateMatrixWorld(true);
        mount=manifest;
        ownerProof=null;ownerUses=0;
        ownerBuffers=new WeakMap();
      }finally{busy=false;}
    },
    async refineOwner(digest){
      if(!warmOwner||!mounted||busy||digest!==(mount.frames[0].canonicalDigest??mount.frames[0].digest))
        throw Error('Owner refinement source changed');
      if(ownerProof)return;
      busy=true;
      try{
        const {proof}=await replay(0,{ownerManifest:mount});
        if(proof?.status!=='resolved'||proof.digest!==digest)throw Error('Unresolved owner source');
        ownerProof=proof;
        ownerBuffers=new WeakMap();
        scene.updateMatrixWorld(true);
      }finally{busy=false;}
    },
    async ownerFrame(shotJob){
      if(!warmOwner||!mounted||busy)throw Error('Owner source not mounted');
      const source=mount.frames[0],ref=shotJob.capturePhysical.frames[0],shot=ref.camera;
      if(shotJob.ownerSourceDigest!==(source.canonicalDigest??source.digest)||shotJob.portraitDigest!==job.portraitDigest||
         ref.clock!==source.clock||ref.capturedAt!==source.capturedAt||ref.portraitDigest!==source.portraitDigest||
         ref.roomRevision!==source.roomRevision||ref.frame!==0||ref.sourceFrame!==0||
         shotJob.lens!==shot.lens||shot.matrix.length!==16||!shot.matrix.every(Number.isFinite))
        throw Error('Owner exposure differs from mounted immutable source');
      busy=true;
      const start=performance.now();
      try{
        camera.matrixAutoUpdate=false;
        camera.matrix.fromArray(shot.matrix);
        camera.matrix.decompose(camera.position,camera.quaternion,camera.scale);
        camera.updateMatrixWorld(true);
        camera.near=shot.near;camera.far=shot.far;camera.fov=shot.fov;
        camera.aspect=shotJob.width/shotJob.height;camera.updateProjectionMatrix();
        scene.updateMatrixWorld(true);
        const cutaway=['room','follow'].includes(shot.lens)?observerCutawayMask(room.root,body,camera):[];
        let freshCast;
        withObserverCutaway(cutaway,()=>{freshCast={...inventory(scene,body,room),video:false}});
        const points=body.posePoints(),pose=projectPose(points,camera,shotJob.width,shotJob.height);
        const reflections=projectReflections(points,camera,freshCast.parts.filter(p=>p.mesh.isReflector).map(p=>p.mesh),shotJob.width,shotJob.height);
        const proof={version:1,status:ownerProof?'resolved':'incomplete',requestId:shotJob.capturePhysical.requestId,
          frame:0,sourceFrame:0,clock:ref.clock,capturedAt:ref.capturedAt,digest:ref.digest,
          material:ownerProof?.material??{status:'retained-source'},contact:ownerProof?.contact??{status:'retained-source'},
          reused:ownerProof?ownerUses>0:true,canonicalDigest:source.canonicalDigest??source.digest,
          refinementMs:ownerProof?(ownerUses?0:ownerProof.refinementMs):performance.now()-start};
        if(ownerProof)ownerUses++;
        freshCast.ownerBuffers=ownerBuffers;
        const ray=await encode(0,camera,shot.focus,freshCast,shot.lens,pose,reflections,proof);
        const packet=await captureViewBuffers(renderer,scene,camera,shotJob.width,shotJob.height,paint=>withObserverCutaway(cutaway,paint));
        const raster=JSON.stringify({...packet,geometry:{pose,reflectedPoses:reflections,camera:{lens:shot.lens,matrix:camera.matrixWorld.toArray(),fov:camera.fov,near:camera.near,far:camera.far,focus:shot.focus}}});
        const size=new DataView(new ArrayBuffer(4));size.setUint32(0,ray.size,true);
        return new Blob([size,ray,raster],{type:'application/octet-stream'});
      }finally{busy=false;}
    },
    async frame(index){
      if(busy||index!==next||index>=job.frames)throw Error('Expected sequential studio frames');
      busy=true;
      try {
        if(job.timeline){
          const change=job.timeline[index];
          for(const key of change.remove)delete state[key];
          Object.assign(state,change.set);
          state.lens=job.lens;state.captureKind='video';
        }else state.clock=job.state.clock+index/job.fps;
        if(replay&&job.rawReplay&&index<job.rawStart){next++;return new Blob([]);}
        let focus,proof;
        if(replay){
          const fallback=!!(retainStill&&job.stillRefinementDeadline&&job.kind==='photo'&&job.frames===1&&!job.rawReplay&&index===0);
          const exposure=await replay(index,{retainedOnly:fallback||!!job.retainOwnerRay});
          const shot=exposure.camera;
          proof=exposure.proof;
          // Preserve the original matrix bit for bit. A decomposition and
          // recompose through Euler angles can change a subpixel ray.
          camera.matrixAutoUpdate=false;
          camera.matrix.fromArray(shot.matrix);
          camera.matrix.decompose(camera.position,camera.quaternion,camera.scale);
          camera.updateMatrixWorld(true);
          camera.near=shot.near;camera.far=shot.far;camera.fov=shot.fov;
          focus=shot.focus;
        }else{
          if(nativeContact)await body.updateAsync(state,state.clock);else body.update(state,state.clock);
          room.update(state);
          focus=setLens(camera,body,state);
        }
        scene.updateMatrixWorld(true);
        camera.aspect=aspect;camera.updateProjectionMatrix();
        let cutaway=replay&&['room','follow'].includes(job.lens)?observerCutawayMask(room.root,body,camera):[];
        if(proof?.status==='incomplete'&&retainStill){
          let retainedCast;
          withObserverCutaway(cutaway,()=>{retainedCast={...inventory(scene,body,room),video:false}});
          const points=job.controlData?body.posePoints():null;
          const pose=points?projectPose(points,camera,job.width,job.height):null;
          const reflections=points?projectReflections(points,camera,retainedCast.parts.filter(p=>p.mesh.isReflector).map(p=>p.mesh),job.width,job.height):null;
          // Server durably verifies the exact fallback before a synchronous
          // nonlinear solve can monopolize this private browser.
          await retainStill(await encode(0,camera,focus,retainedCast,job.lens,pose,reflections,proof));
          const exposure=await replay(index);
          proof=exposure.proof;
          scene.updateMatrixWorld(true);
          cutaway=['room','follow'].includes(job.lens)?observerCutawayMask(room.root,body,camera):[];
        }
        if(!cast){
          withObserverCutaway(cutaway,()=>{cast={...inventory(scene,body,room),video:job.frames>1}});
        }
        const points=job.controlData?body.posePoints():null;
        const pose=points?projectPose(points,camera,job.width,job.height):null;
        const reflections=points?projectReflections(points,camera,cast.parts.filter(p=>p.mesh.isReflector).map(p=>p.mesh),job.width,job.height):null;
        let blob;
        if(job.rawReplay){
          if(index<job.rawStart)blob=new Blob([]);
          else{
            const ordinal=rays.get(index);
            const ray=ordinal===undefined?null:await encode(ordinal,camera,focus,cast,job.lens,pose,reflections,proof);
            const packet=await captureViewBuffers(renderer,scene,camera,job.width,job.height,paint=>withObserverCutaway(cutaway,paint));
            const raster=JSON.stringify({...packet,geometry:{pose,reflectedPoses:reflections,camera:{lens:job.lens,matrix:camera.matrixWorld.toArray(),fov:camera.fov,near:camera.near,far:camera.far,focus}}});
            if(ray){
              const size=new DataView(new ArrayBuffer(4));
              size.setUint32(0,ray.size,true);
              blob=new Blob([size,ray,raster],{type:'application/octet-stream'});
            }else blob=new Blob([raster],{type:'application/json'});
          }
        }else blob=await encode(index,camera,focus,cast,job.lens,pose,reflections,proof);
        next++;
        return blob;
      } finally {busy=false}
    }
  };
}
