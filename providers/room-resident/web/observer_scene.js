// A separate Chromium browsing context draws completed poses without running
// physics. Only the authoritative renderer writes to the simulation.
import {mountSolvedGeometry} from './solved_geometry.js';
import {Quaternion,BufferGeometry,BufferAttribute,Matrix4,Vector3,Material} from 'three';
export function observerDimensions(ratio){
  const aspect=Math.min(2.5,Math.max(.45,Number(ratio)||1));
  const even=n=>Math.max(2,2*Math.round(n/2));
  return [even(1280*Math.min(1,aspect)),even(1280/Math.max(1,aspect))];
}
// The room and follow cameras apply pitch as an offset from these exact
// initial spherical elevations. Clamp the stored offset, not merely the
// rendered angle, so reversing a drag always leaves either pole immediately.
export function observerOrbitDrag(yaw,pitch,dx,dy,width,height,lens,aspect){
  if(![yaw,pitch,dx,dy,width,height,aspect].every(Number.isFinite)||width<=1||height<=1)
    return {yaw,pitch};
  const base=lens==='follow'?Math.atan2(1,.13):
    Math.atan2(Math.hypot(.67,Math.max(5.95,7.12/aspect)),1.8);
  const minimum=base-(Math.PI-.012),maximum=base-.012;
  const normalized=Math.atan2(Math.sin(yaw-dx*Math.PI*2/width),Math.cos(yaw-dx*Math.PI*2/width));
  const actual=Math.max(minimum,Math.min(maximum,pitch));
  return {yaw:normalized,pitch:Math.max(minimum,Math.min(maximum,actual+dy*Math.PI/height))};
}
const presentationOriginal=new WeakMap();
const excluded=node=>node.name==='Portrait hair detail'||node.isCamera;
function copiedSurface(original,view){
  if(original===view||!original.isSkinnedMesh||original.visible||!view.isMesh||view.isSkinnedMesh||
      original.children.length||view.children.length||original.name!==view.name||
      !original.geometry||!view.geometry||original.geometry===view.geometry||
      !view.geometry.attributes.position||!view.geometry.index||
      Array.isArray(original.material)||Array.isArray(view.material)||!original.material||!view.material||
      original.material.type!==view.material.type||original.material.name!==view.material.name||
      view.material.map&&view.material.map!==original.material.map)return false;
  // The native visual replacement copies the actual authored object's local
  // frame, material identity, flags and shallow metadata. Never guess from a
  // garment name or nearest node; ambiguous copies remain separate.
  return original.position.equals(view.position)&&original.quaternion.equals(view.quaternion)&&original.scale.equals(view.scale)&&
    original.matrix.equals(view.matrix)&&original.matrixAutoUpdate===view.matrixAutoUpdate&&
    original.layers.mask===view.layers.mask&&original.castShadow===view.castShadow&&original.receiveShadow===view.receiveShadow&&
    original.renderOrder===view.renderOrder&&
    Object.keys(original.userData).length===Object.keys(view.userData).length&&
    Object.keys(original.userData).every(key=>original.userData[key]===view.userData[key]);
}
export function modelNodes(root){
  const nodes=[];
  function walk(node){
    if(excluded(node))return;
    nodes.push(node);
    const children=node.children.filter(child=>!excluded(child)),replacements=new Map(),used=new Set();
    for(const original of children){
      if(!original.isSkinnedMesh||original.visible)continue;
      const matches=children.filter(view=>copiedSurface(original,view));
      if(matches.length!==1)continue;
      const view=matches[0];
      if(children.filter(other=>copiedSurface(other,view)).length!==1)continue;
      replacements.set(original,view);used.add(view);presentationOriginal.set(view,original);
    }
    for(const child of children){
      if(used.has(child))continue;
      const view=replacements.get(child);
      if(view)nodes.push(view);else walk(child);
    }
  }
  walk(root);
  return nodes;
}
function nodeIdentity(node,root){
  const segments=[];
  for(let o=presentationOriginal.get(node)||node;o!==root;){
    const parent=o.parent;if(!parent)throw Error('Presentation node detached');
    const ordinal=parent.children.filter(child=>!excluded(child)&&child.name===o.name&&child.type===o.type).indexOf(o);
    if(ordinal<0)throw Error('Presentation node path missing');
    segments.push([o.name,o.type,ordinal]);o=parent;
  }
  return JSON.stringify(segments.reverse());
}
// The native renderer updates custom shader state in its physical facial
// and material solvers. These uniforms are separate from mesh attributes.
// Observe only custom numeric uniforms exposed by actual Three compilation;
// renderer-owned standard lighting, GPU textures and sampler resources stay local.
const materialState=new WeakMap();
function uniformValue(value){
  if(typeof value==='number'&&Number.isFinite(value)||typeof value==='boolean')return value;
  const vector=value?.isColor||value?.isVector2||value?.isVector3||value?.isVector4||
    value?.isMatrix3||value?.isMatrix4||value?.isQuaternion;
  const values=vector?value.toArray():Array.isArray(value)||ArrayBuffer.isView(value)?Array.from(value):null;
  return values&&values.every(Number.isFinite)?values:undefined;
}
function setUniform(slot,value){
  const target=slot.value;
  if(typeof value==='number'||typeof value==='boolean'){
    if(typeof target===typeof value)slot.value=value;
  }else if(Array.isArray(value)){
    const actual=uniformValue(target);
    if(!Array.isArray(actual)||actual.length!==value.length)return;
    if(target?.fromArray)target.fromArray(value);
    else if(ArrayBuffer.isView(target))target.set(value);
    else if(Array.isArray(target))for(let i=0;i<value.length;i++)target[i]=value[i];
  }
}
function liveSlots(entry,key){
  const refs=entry.slots.get(key)||[],slots=[];
  const alive=refs.filter(ref=>{const slot=ref.deref();if(slot)slots.push(slot);return !!slot});
  if(alive.length!==refs.length)entry.slots.set(key,alive);
  return slots;
}
function registerMaterial(material){
  if(!material?.isMaterial||typeof material.onBeforeCompile!=='function'||material.onBeforeCompile===Material.prototype.onBeforeCompile)return;
  let entry=materialState.get(material);if(entry)return entry;
  entry={slots:new Map(),pending:null};materialState.set(material,entry);
  const original=material.onBeforeCompile;
  if(material.customProgramCacheKey===Material.prototype.customProgramCacheKey)
    material.customProgramCacheKey=()=>original.toString();
  material.onBeforeCompile=function(shader,renderer){
    const before=new Map(Object.entries(shader.uniforms));
    original.call(this,shader,renderer);
    for(const [key,slot] of Object.entries(shader.uniforms)){
      if(before.get(key)===slot||uniformValue(slot.value)===undefined)continue;
      if(!liveSlots(entry,key).includes(slot)){
        entry.slots.set(key,[...(entry.slots.get(key)||[]),typeof WeakRef==='function'?new WeakRef(slot):{deref:()=>slot}]);
      }
      if(entry.pending&&Object.hasOwn(entry.pending,key))setUniform(slot,entry.pending[key]);
    }
  };
  return entry;
}
export function prepareObserverMaterials(root,renderer,camera,scene){
  root.traverse(node=>{for(const material of [].concat(node.material||[]))registerMaterial(material)});
  // Capture the real native callbacks before the first pose publication,
  // including eyes which may not be in the authority's phone/eye camera.
  // Compile only visible custom materials, once, against the true scene lights.
  const prepared=new Set();
  root.traverseVisible(node=>{
    if(!node.isMesh||![].concat(node.material||[]).some(m=>materialState.has(m)&&!prepared.has(m)))return;
    renderer.compile(node,camera,scene);
    for(const m of [].concat(node.material||[]))prepared.add(m);
  });
}
function snapshotUniforms(material){
  if(Array.isArray(material))return material.map(snapshotUniforms);
  const entry=registerMaterial(material);if(!entry)return null;
  const values={};
  for(const key of entry.slots.keys()){
    const slot=liveSlots(entry,key)[0];if(!slot)continue;
    const value=uniformValue(slot.value);if(value!==undefined)values[key]=value;
  }
  return Object.keys(values).length?values:null;
}
function restoreUniforms(material,current,previous,t){
  if(Array.isArray(material)){if(Array.isArray(current))material.forEach((m,i)=>restoreUniforms(m,current[i],previous?.[i],t));return}
  const entry=registerMaterial(material);if(!entry||!current)return;
  const values={};
  for(const [key,value] of Object.entries(current)){
    const prev=previous?.[key];
    // Uniform arrays describing articulated surfaces follow the same
    // displayed interpolation as their geometry. Endpoints remain exact.
    values[key]=t<1&&Array.isArray(value)&&Array.isArray(prev)&&prev.length===value.length
      ? value.map((v,i)=>lerp(prev[i],v,t)):value;
    for(const slot of liveSlots(entry,key))setUniform(slot,values[key]);
  }
  entry.pending=values;
}
export function readPose(nodes){
  const pose=new Float32Array(nodes.length*11),shapes=[],manual=[];
  for(let i=0;i<nodes.length;i++){
    const o=nodes[i],p=i*11;
    o.position.toArray(pose,p);o.quaternion.toArray(pose,p+3);o.scale.toArray(pose,p+7);
    // Explicit matrix-driven native nodes (such as the refined face root)
    // keep their actual affine transform outside these TRS properties.
    if(!o.matrixAutoUpdate)manual.push({i,matrix:o.matrix.toArray()});
    pose[p+10]=+o.visible;
    const g=o.geometry;
    if(!g||!o.visible)continue;
    let visible=true;
    for(let a=o.parent;a;a=a.parent)if(!a.visible){visible=false;break}
    if(!visible)continue;
    const attrs={},formats={},solved=!!g.userData.solvedGarment||presentationOriginal.has(o);
    for(const key of solved?Object.keys(g.attributes):['position','normal','color','uv']){
      const attr=g.attributes[key];
      if(attr&&!attr.isInterleavedBufferAttribute&&(solved||attr.version>0||key==='color'&&o.material?.userData?.roomDye)){
        attrs[key]=attr.array;
        formats[key]=[attr.itemSize,attr.normalized];
      }
    }
    const index=g.index&&(solved||g.index.version>0||g.userData.garmentPattern)?g.index.array:null;
    const m=o.material;
    const uniforms=snapshotUniforms(m);
    shapes.push({i,attrs,formats,uniforms,solved,material:solved?{vertexColors:!!m?.vertexColors,mapPresent:!!m?.map,side:m?.side,metalness:m?.metalness,transparent:m?.transparent,alphaTest:m?.alphaTest,depthWrite:m?.depthWrite,depthTest:m?.depthTest}:null,groups:solved?g.groups.map(x=>({...x})):null,dyed:!!m?.userData?.roomDye,roughness:m?.roughness,index,count:g.index?.count,morph:o.morphTargetInfluences,skin:!!o.isSkinnedMesh,range:g.drawRange,
      color:m?.color?.getHex(),opacity:m?.opacity});
  }
  // postMessage clones synchronously. Do not detach any solver storage.
  return {pose,shapes,manual,nodeKeys:nodes.map(node=>nodeIdentity(node,nodes[0]))};
}
const lerp=(a,b,t)=>a+t*(b-a);
export function posePlayer(root,afterPose){
  const enrolled=modelNodes(root),byKey=new Map(enrolled.map(node=>[nodeIdentity(node,root),node])),a=new Quaternion(),b=new Quaternion();
  let nodes=enrolled;
  const originals=new WeakMap(),solvedSurfaces=new WeakMap();
  const ma=new Matrix4(),mb=new Matrix4(),check=new Matrix4();
  const ap=new Vector3(),bp=new Vector3(),as=new Vector3(),bs=new Vector3();
  function decomposeExact(m,p,q,s){
    m.decompose(p,q,s);check.compose(p,q,s);
    // Non-TRS authored affine transforms must remain exact, not silently
    // acquire shear/scale errors through interpolation.
    return m.elements.every((v,i)=>Math.abs(v-check.elements[i])<=1e-10*Math.max(1,Math.abs(v)));
  }
  let last,next,at=0,span=0,previousT=-1;
  function accept(frame,now){
    if(!frame.pose||frame.pose.length!==enrolled.length*11)throw Error('Presentation topology changed: source '+(frame.pose?.length/11)+' enrolled '+enrolled.length);
    if(frame.nodeKeys){
      const unique=new Set(frame.nodeKeys);
      if(frame.nodeKeys.length!==enrolled.length||unique.size!==enrolled.length||frame.nodeKeys.some(key=>!byKey.has(key)))
        throw Error('Presentation node identity mismatch: unmatched '+frame.nodeKeys.filter(key=>!byKey.has(key)).length);
      nodes=frame.nodeKeys.map(key=>byKey.get(key));
    }else nodes=enrolled;
    const aligned=!!next&&(!frame.nodeKeys&&!next.nodeKeys||frame.nodeKeys&&next.nodeKeys&&frame.nodeKeys.every((key,i)=>key===next.nodeKeys[i]));
    const same=aligned&&frame.identity===next.identity&&!frame.immediate;
    last=same?next:null;
    next=frame;
    next.byIndex=new Map(next.shapes.map(v=>[v.i,v]));
    next.manualByIndex=new Map((next.manual||[]).map(v=>[v.i,v.matrix]));
    span=last?Math.min(750,Math.max(16,now-at)):0;
    at=now;previousT=-1;
  }
  function present(now){
    if(!next)return false;
    const t=span?Math.min(1,Math.max(0,(now-at)/span)):1;
    if(previousT===t)return false;
    const fresh=previousT<0;previousT=t;
    const old=last?.pose||next.pose,v=next.pose;
    for(let i=0;i<nodes.length;i++){
      const o=nodes[i],p=i*11;
      o.visible=!!v[p+10];
      const f=old[p+10]===v[p+10]?t:1;
      const exact=next.manualByIndex.get(i);
      if(exact){
        o.matrixAutoUpdate=false;
        const prev=last?.manualByIndex.get(i);
        if(f<1&&prev&&decomposeExact(ma.fromArray(prev),ap,a,as)&&decomposeExact(mb.fromArray(exact),bp,b,bs)){
          o.matrix.compose(ap.lerp(bp,f),a.slerp(b,f),as.lerp(bs,f));
        }else o.matrix.fromArray(exact);
        // Never call updateMatrix on an authored manual transform.
        o.matrixWorldNeedsUpdate=true;
      }else{
        if(next.manual)o.matrixAutoUpdate=true;
        o.position.set(lerp(old[p],v[p],f),lerp(old[p+1],v[p+1],f),lerp(old[p+2],v[p+2],f));
        o.quaternion.slerpQuaternions(a.fromArray(old,p+3),b.fromArray(v,p+3),f);
        o.scale.set(lerp(old[p+7],v[p+7],f),lerp(old[p+8],v[p+8],f),lerp(old[p+9],v[p+9],f));
        if(!o.matrixAutoUpdate)o.updateMatrix();
      }
    }
    for(const item of next.shapes){
      const o=nodes[item.i],prev=last?.byIndex.get(item.i);
      if(fresh&&!!item.solved!==solvedSurfaces.has(o)){
        if(item.solved){
          const geometry=new BufferGeometry(),material=o.material;
          const unmount=mountSolvedGeometry(o,geometry);
          o.material=material.clone();
          o.material.vertexColors=!!item.attrs.color;
          if(item.dyed||item.material?.mapPresent===false)o.material.map=null;
          solvedSurfaces.set(o,()=>{
            geometry.dispose();o.material.dispose();o.material=material;unmount();
          });
        }else{
          solvedSurfaces.get(o)();solvedSurfaces.delete(o);
        }
      }
      const g=o.geometry;
      if(!g)throw Error('Presentation mesh missing');
      if(fresh){
        o.isSkinnedMesh=item.skin;
        if(item.solved){o.boundingSphere=o.boundingBox=null;}else if(item.dyed&&!originals.has(o)){
          originals.set(o,{material:o.material,color:g.attributes.color});
          o.material=o.material.clone();
          o.material.vertexColors=true;o.material.map=null;
          g.deleteAttribute('color');
        }else if(!item.dyed&&originals.has(o)){
          const original=originals.get(o);
          o.material.dispose();o.material=original.material;
          if(original.color)g.setAttribute('color',original.color);
          else g.deleteAttribute('color');
          originals.delete(o);
        }
        const m=o.material;
        if(item.solved&&m&&item.material){for(const k of ["vertexColors","side","metalness","transparent","alphaTest","depthWrite","depthTest"])if(item.material[k]!==undefined)m[k]=item.material[k];}
        if(item.solved&&item.groups){g.clearGroups();for(const row of item.groups)g.addGroup(row.start,row.count,row.materialIndex);}
        if(m&&item.roughness!=null)m.roughness=item.roughness;
        if(m?.color&&item.color!=null)m.color.setHex(item.color);
        if(m&&item.opacity!=null)m.opacity=item.opacity;
        g.setDrawRange(item.range.start,item.range.count);
        if(item.index){
          if(!g.index||g.index.array.length!==item.index.length)g.setIndex(new BufferAttribute(item.index.slice(),1));
          else {g.index.array.set(item.index);g.index.needsUpdate=true}
          g.index.count=item.count;
        }
      }
      restoreUniforms(o.material,item.uniforms,prev?.uniforms,t);
      if(item.morph&&o.morphTargetInfluences)for(let j=0;j<item.morph.length;j++)
        o.morphTargetInfluences[j]=lerp(prev?.morph?.[j]??item.morph[j],item.morph[j],t);
      for(const key in item.attrs){
        const data=item.attrs[key],before=prev?.attrs[key];
        // The native kit may expand attributes on the first deformation.
        const [size,normalized]=item.formats[key];
        let dst=g.attributes[key];
        if(!dst||dst.isInterleavedBufferAttribute||dst.itemSize!==size||dst.normalized!==normalized||
            dst.array.constructor!==data.constructor||dst.array.length!==data.length){
          dst=new BufferAttribute(data.slice(),size,normalized);
          g.setAttribute(key,dst);
        }
        if(t<1&&before?.length===data.length&&(key==='position'||key==='normal')){
          const d=dst.array;
          for(let k=0;k<d.length;k++)d[k]=before[k]+(data[k]-before[k])*t;
        }else if(fresh||key==='position'||key==='normal')dst.array.set(data);
        else continue;
        dst.needsUpdate=true;
        if(key==='position'&&o.frustumCulled)g.boundingSphere=null;
      }
    }
    root.updateMatrixWorld(true);
    afterPose?.();
    return true;
  }
  return {accept,present};
}
export function captureDemand(state) {
  return {eyes:!!(state.execution?.eyeDemand||state.motor||state.fitMotion),
    phone:!!(state.shutter||state.recording||state.execution?.phoneDemand)};
}
export function publisher({resident=false,onDemand=false,localSession=null,report=()=>{}}={}){
  // A resident display stays on this machine. Retain one immutable completed
  // pose while its presentation process is starting or drawing a prior pose.
  let queued,sequence=0,waitingSequence=0,acknowledged=0,childID=null,waitingSource=null,displayedSource=null,lastSubmitted=null,preparedSequence=0;
  const poseWaiters=new Set();
  const signalPose=()=>{for(const check of [...poseWaiters])check()};
  function flush(){
    if(!queued||waiting||!ready||!channel)return;
    waitingSequence=queued.publication;waitingSource=queued.acceptedPose?.captureSource?.id??null;channel.postMessage(queued);waiting=true;queued=undefined;
  }
  let channel,ready=false,waiting=false,painted=false,beat=0,opened=-Infinity,lastDemand=0,nodes,lastNodeCount;
  let lastPaint=-Infinity,paintedGeneration,expiry,hasPose=false;
  // A heartbeat or a prior camera's successful upload cannot prove this
  // camera is receiving images. Allow authority fallback at once on a
  // camera switch or after several missed one-second still refreshes.
  function paintedFor(demand){
    return painted&&(!localSession||!demand||
      paintedGeneration===demand.id&&performance.now()-lastPaint<4000);
  }
  const stop=()=>{
    clearTimeout(expiry);expiry=undefined;
    if(childID)report("channel-stop",{child:childID});
    channel?.postMessage({stop:true});channel?.close();
    channel=null;ready=waiting=painted=false;nodes=null;queued=undefined;waitingSequence=0;waitingSource=displayedSource=null;signalPose();
  };
  function start(){
    if(!globalThis.BroadcastChannel||!globalThis.crypto?.randomUUID)return false;
    const now=performance.now();
    if(!channel&&now-opened>55000){
      const nonce=crypto.randomUUID();childID=nonce;
      report("channel-open",{child:nonce});opened=beat=now;
      channel=new BroadcastChannel('room-display-'+nonce);
      channel.onmessage=({data})=>{
        if(data?.error){report('channel-error',{child:childID,error:data.error});console.warn('Independent observer failed:',data.error);stop();return}
        beat=performance.now();
        if(data?.ready){
          // The same display tab may have reloaded after losing WebGL.
          // It has no scene or image until the next pose is acknowledged.
          ready=true;waiting=painted=false;waitingSequence=0;hasPose=false;
          report("channel-ready",{child:childID});}
        if(data?.ack&&waiting){hasPose=true;acknowledged=waitingSequence;displayedSource=waitingSource??displayedSource;waitingSource=null;waiting=false;report("pose-ack",{child:childID,publication:acknowledged});}
        if(data?.painted){
          painted=true;paintedGeneration=data.generation;lastPaint=beat;
        }
        flush();signalPose();
      };
      // No opener allows an independent renderer process. The random
      // fragment never travels to the HTTP server or to an owner browser.
      const url=new URL('/',location.origin);
      url.hash=new URLSearchParams({presentation:nonce,render:sessionStorage.getItem('render'),...(resident?{resident:'1'}:{}),...(localSession?{localPresentationSession:localSession}:{})});
      window.open(url,'_blank','noopener,noreferrer');
    }
    return !!channel;
  }
  function needsPose(){
    if(!localSession)return false;
    maintainDisplay(performance.now());
    return !!channel&&ready&&!hasPose&&!waiting&&!queued;
  }
  function maintainDisplay(now){
    // Shader compilation on a heavily loaded Mac can take seconds.
    // Keep the authority serving fallback JPEGs until the first frame.
    // After a synchronous local solve the child's heartbeats may all be
    // queued behind the current JS task. Recheck after yielding, without
    // blocking publication or letting a dead display keep its lease forever.
    if(channel&&now-beat>(painted?6000:50000)){
      if(!localSession)stop();
      else if(expiry===undefined){
        const previous=beat;
        expiry=setTimeout(()=>{
          expiry=undefined;
          if(beat===previous){
            stop();opened=-Infinity;start();
          }
        },1500);
      }
    }
    start();
  }
  function availableFor(state){
    if(!globalThis.BroadcastChannel||!globalThis.crypto?.randomUUID)return false;
    const now=performance.now();
    if(!state.observer&&(!resident||onDemand)){
      if(channel&&now-lastDemand>(onDemand?8000:30000)){stop();if(onDemand)opened=-Infinity;}
      return false;
    }
    lastDemand=now;maintainDisplay(now);
    return !!channel&&(resident||ready);
  }
  function posePacket(body,state,identity,immediate,workshop,materialView){
    nodes=modelNodes(body.root);
    const {brain,appearance,motionLearning,playSetup,portraitVersions,
      wardrobeCheckpoint,physicalRecoveryPose,...snapshot}=state;
    if(workshop&&workshop.epoch===state.textiles?.epoch&&workshop.seq>state.textiles.seq)
      snapshot.textiles=workshop.snapshot();
    if(materialView?.quiltSurface)snapshot.quiltSurface=materialView.quiltSurface;
    if(materialView?.textiles)snapshot.textiles=materialView.textiles;
    return {...readPose(nodes),state:snapshot,identity,preparedOrder:++preparedSequence,immediate:resident||immediate,
      acceptedPose:{poseAt:materialView?.poseAt??Date.now()/1000,bodyClock:materialView?.poseClock??state.clock,materialPending:!!materialView?.pending,captureSource:materialView?.captureSource??null}};
  }
  function sendPacket(packet){
    if(!waiting||resident){
      packet.publication=++sequence;
      lastSubmitted={revision:packet.state.roomRevision,epoch:packet.state.physicalEpoch,clock:packet.acceptedPose.bodyClock,order:packet.preparedOrder};
      if(!ready||waiting){queued=structuredClone(packet);report("pose-queued",{child:childID,publication:packet.publication,...packet.acceptedPose});}
      else{waitingSequence=packet.publication;waitingSource=packet.acceptedPose?.captureSource?.id??null;channel.postMessage(packet);waiting=true;}
    }
    return paintedFor(packet.state.observer);
  }
  function publish(body,state,identity,immediate=false,workshop,materialView=null){
    if(!availableFor(state))return false;
    if(!waiting||resident)return sendPacket(posePacket(body,state,identity,immediate,workshop,materialView));
    return paintedFor(state.observer);
  }
  // Freeze the actual body/material geometry before the archive upload can
  // yield. This packet is private to the producer and never displayed
  // while its source ID is only a reservation.
  function freezePose(body,state,identity,immediate=false,workshop,materialView=null){
    if(!availableFor(state))return null;
    return structuredClone(posePacket(body,state,identity,immediate,workshop,materialView));
  }
  function publishFrozen(packet,receipt){
    if(!packet||!receipt||receipt.id!==packet.acceptedPose.captureSource?.id||
       receipt.clock!==packet.acceptedPose.bodyClock||receipt.roomRevision!==packet.state.roomRevision)return false;
    if(lastSubmitted&&lastSubmitted.revision===packet.state.roomRevision&&lastSubmitted.epoch===packet.state.physicalEpoch&&
       (lastSubmitted.order>packet.preparedOrder||lastSubmitted.clock>packet.acceptedPose.bodyClock))return false;
    if(!availableFor(packet.state))return false;
    packet.acceptedPose.captureSource=receipt;
    return sendPacket(packet);
  }
  // The next long local solve must not starve the ready/ack callback for
  // an actually accepted pose. A healthy child may take as long as needed;
  // its existing 50s startup heartbeat lease supplies failure/fallback.
  function waitForPose(){
    if(!(localSession||resident&&onDemand)||!channel||!sequence)return Promise.resolve(false);
    const target=sequence,owner=channel,started=performance.now();
    return new Promise(resolve=>{
      let timer;
      const check=()=>{
        clearTimeout(timer);
        if(channel!==owner||acknowledged>=target){
          poseWaiters.delete(check);const accepted=channel===owner&&acknowledged>=target;report("wait-result",{publication:target,eligible:accepted,reason:accepted?"acknowledged":"channel-closed"});resolve(accepted);return;
        }
        // A child can heartbeat while blocked on scene restore. Only an
        // actual pose acknowledgement satisfies a publication wait.
        const remaining=50000-(performance.now()-(localSession?started:beat));
        if(remaining<=0){report("channel-error",{child:childID,reason:"heartbeat-expired"});stop();return}
        timer=setTimeout(check,remaining);
      };
      poseWaiters.add(check);check();
    });
  }
  window.addEventListener('pagehide',stop,{once:true});
  return {start,publish,freezePose,publishFrozen,stop,needsPose,waitForPose,paintedFor,sourcePins:()=>[waitingSource,displayedSource,queued?.acceptedPose?.captureSource?.id].filter(Boolean),get painted(){return painted}};
}
// A retained camera redraw is only the last accepted pose. The physical
// authority is still solving separately, with its own revision and clock.
// Complete the real JPEG uploads before re-entering a potentially long solve.
// Owner feedback leads; lens and eye publication remain their own receipts.
export async function publishAcceptedFrames({observer,phone,eyes,independent=false,shutter=false}){
  if(!independent){for(const publish of [observer,phone,eyes])if(publish)await publish();return;}
  // Each producer snapshots actual pixels and immutable source/camera metadata
  // synchronously before yielding to JPEG/HTTP. Only a real shutter requires
  // the parent to await its delivery; a slow preview must not stall physics.
  const started=[observer,phone,eyes].map(publish=>{try{return publish?Promise.resolve(publish()):null;}catch(error){return Promise.reject(error);}});
  for(const [i,task] of started.entries())if(task&&!(shutter&&i===1))void task.catch(console.warn);
  if(shutter&&started[1])await started[1];
}
export function samePresentationCamera(a,b){
  return !!a&&!!b&&['id','lens','yaw','pitch','zoom','aspect','panX','panY','dermisContrast'].every(key=>(a[key]??null)===(b[key]??null));
}
// Per-view delivery receipts are separate from the numerical clock. Only
// the first successful draw at the original camera can be a fresh view.
// Repainting, even with exactly the same bytes, cannot renew a pick.
export function presentationSchedule(){
  const sent=new Map();
  return function plan(demand,original,pose,publication,now,wall){
    const previous=sent.get(demand.id);
    const repeated=previous?.publication===publication;
    if(repeated&&samePresentationCamera(previous.camera,demand)&&now-previous.at<1000)return null;
    const fresh=!repeated&&!pose.materialPending&&!pose.captureSource?.archiving&&samePresentationCamera(original,demand)&&
      wall>=pose.poseAt&&wall-pose.poseAt<2.5;
    return {
      receipt:fresh?null:pose,
      delivered(){
        if(sent.size>=8&&!sent.has(demand.id))sent.delete(sent.keys().next().value);
        sent.set(demand.id,{camera:demand,publication,at:now});
      }
    };
  };
}
export function retainedPresentationDemand(response,state,portrait){
  if(!response?.demand||!state||response.revision!==state.roomRevision||
     response.portraitDigest!==portrait||response.outfit!==state.presentationOutfit)return null;
  return response.demand;
}
export function presentationChannel(nonce,receive,close,resident=false){
  const channel=new BroadcastChannel('room-display-'+nonce);
  let last=performance.now(),closed=false;
  function finish(error){
    if(closed)return;
    closed=true;
    if(error)channel.postMessage({error:String(error.message||error).slice(0,160)});
    clearInterval(timer);channel.close();close(error);window.close();
  }
  const timer=setInterval(()=>{
    if(!resident&&performance.now()-last>45000)finish();
    else channel.postMessage({alive:true});
  },1000);
  channel.onmessage=async({data})=>{
    if(data.stop)return finish();
    try{last=performance.now();await receive(data);if(!closed)channel.postMessage({ack:true})}
    catch(e){finish(e)}
  };
  channel.postMessage({ready:true});
  finish.painted=generation=>{if(!closed)channel.postMessage({painted:true,generation})};
  return finish;
}

// A head-mounted optical basis belongs to the accepted scene, independent
// of owner orbit, display aspect, interpolation and Android observation time.
export function residentEyeExposure(pose,state,current,portrait,outfit){
  const rec=pose?.captureSource,camera=rec?.cameraBases?.eyes;
  if(!rec||!camera||!state||!current||current.eyeSourceId===rec.id||
     state.roomRevision!==current.revision||current.outfit!==outfit||
     state.portraitDigest!==portrait||current.portraitDigest!==portrait||
     state.clock!==pose.bodyClock||rec.clock!==pose.bodyClock||
     camera.matrix?.length!==16||!camera.matrix.every(Number.isFinite)||
     !(camera.near>0&&camera.near<camera.far&&camera.fov>0&&camera.fov<180))return null;
  return {id:rec.id,clock:rec.clock,camera,revision:state.roomRevision,outfit,pending:!!pose.materialPending};
}

export function installEyeBasis(camera,basis){
  // A detached camera avoids applying the live head parent a second time.
  // Keep the complete world transform, including any authored scale.
  camera.matrixAutoUpdate=false;
  camera.matrix.fromArray(basis.matrix);
  camera.matrixWorldNeedsUpdate=true;
  camera.updateMatrixWorld(true);
  camera.fov=basis.fov;camera.near=basis.near;camera.far=basis.far;
  camera.aspect=360/640;camera.updateProjectionMatrix();
  return camera;
}
