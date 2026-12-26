// A separate Chromium browsing context draws completed poses without running
// physics. Only the authoritative renderer writes to the simulation.
import {Quaternion,BufferAttribute,Matrix4,Vector3} from 'three';
export function observerDimensions(ratio){
  const aspect=Math.min(2.5,Math.max(.45,Number(ratio)||1));
  const even=n=>Math.max(2,2*Math.round(n/2));
  return [even(1280*Math.min(1,aspect)),even(1280/Math.max(1,aspect))];
}
export function modelNodes(root){
  const nodes=[];
  function walk(node){
    if(node.name==='Portrait hair detail'||node.isCamera)return;
    nodes.push(node);
    for(const child of node.children)walk(child);
  }
  walk(root);
  return nodes;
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
    const attrs={},formats={};
    for(const key of ['position','normal','color','uv']){
      const attr=g.attributes[key];
      if(attr&&!attr.isInterleavedBufferAttribute&&(attr.version>0||key==='color'&&o.material?.userData?.roomDye)){
        attrs[key]=attr.array;
        formats[key]=[attr.itemSize,attr.normalized];
      }
    }
    const index=g.index&&(g.index.version>0||g.userData.garmentPattern)?g.index.array:null;
    const m=o.material;
    shapes.push({i,attrs,formats,dyed:!!m?.userData?.roomDye,roughness:m?.roughness,index,count:g.index?.count,morph:o.morphTargetInfluences,skin:o.isSkinnedMesh,range:g.drawRange,
      color:m?.color?.getHex(),opacity:m?.opacity});
  }
  // postMessage clones synchronously. Do not detach any solver storage.
  return {pose,shapes,manual};
}
const lerp=(a,b,t)=>a+t*(b-a);
export function posePlayer(root,afterPose){
  const nodes=modelNodes(root),a=new Quaternion(),b=new Quaternion();
  const originals=new WeakMap();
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
    if(!frame.pose||frame.pose.length!==nodes.length*11)throw Error('Presentation topology changed');
    const same=next&&frame.identity===next.identity&&!frame.immediate;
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
      const o=nodes[item.i],g=o.geometry,prev=last?.byIndex.get(item.i);
      if(!g)throw Error('Presentation mesh missing');
      if(fresh){
        o.isSkinnedMesh=item.skin;
        if(item.dyed&&!originals.has(o)){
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
export function publisher(){
  let channel,ready=false,waiting=false,painted=false,beat=0,opened=-Infinity,lastDemand=0,nodes,lastNodeCount;
  const stop=()=>{
    channel?.postMessage({stop:true});channel?.close();
    channel=null;ready=waiting=painted=false;nodes=null;
  };
  function publish(body,state,identity,immediate=false,workshop){
    if(!globalThis.BroadcastChannel||!globalThis.crypto?.randomUUID)return false;
    const now=performance.now();
    if(!state.observer){
      if(channel&&now-lastDemand>30000)stop();
      return false;
    }
    lastDemand=now;
    // Shader compilation on a heavily loaded Mac can take seconds.
    // Keep the authority serving fallback JPEGs until the first frame.
    if(channel&&now-beat>(painted?6000:50000))stop();
    if(!channel&&now-opened>55000){
      const nonce=crypto.randomUUID();
      opened=beat=now;
      channel=new BroadcastChannel('room-display-'+nonce);
      channel.onmessage=({data})=>{
        if(data?.error){console.warn('Independent observer failed:',data.error);stop();return}
        beat=performance.now();
        if(data?.ready){ready=true;waiting=false}
        if(data?.ack)waiting=false;
        if(data?.painted)painted=true;
      };
      // No opener allows an independent renderer process. The random
      // fragment never travels to the HTTP server or to an owner browser.
      const url=new URL('/',location.origin);
      url.hash=new URLSearchParams({presentation:nonce,render:sessionStorage.getItem('render')});
      window.open(url,'_blank','noopener,noreferrer');
    }
    if(!channel||!ready)return false;
    if(!waiting){
      if(!nodes||lastNodeCount!==body.root.children.length){
        nodes=modelNodes(body.root);lastNodeCount=body.root.children.length;
      }
      const {brain,appearance,motionLearning,playSetup,portraitVersions,...snapshot}=state;
      // Observer demand is backpressured. Sample the same live topology
      // as the body pose, independently of the slower persistence cadence.
      if(workshop&&workshop.epoch===state.textiles?.epoch&&workshop.seq>state.textiles.seq)
        snapshot.textiles=workshop.snapshot();
      channel.postMessage({...readPose(nodes),state:snapshot,identity,immediate});
      waiting=true;
    }
    return painted;
  }
  window.addEventListener('pagehide',stop,{once:true});
  return {publish,stop};
}
export function presentationChannel(nonce,receive,close){
  const channel=new BroadcastChannel('room-display-'+nonce);
  let last=performance.now(),closed=false;
  function finish(error){
    if(closed)return;
    closed=true;
    if(error)channel.postMessage({error:String(error.message||error).slice(0,160)});
    clearInterval(timer);channel.close();close();window.close();
  }
  const timer=setInterval(()=>{
    if(performance.now()-last>45000)finish();
    else channel.postMessage({alive:true});
  },1000);
  channel.onmessage=({data})=>{
    if(data.stop)return finish();
    try{last=performance.now();receive(data);channel.postMessage({ack:true})}
    catch(e){finish(e)}
  };
  channel.postMessage({ready:true});
  finish.painted=()=>{if(!closed)channel.postMessage({painted:true})};
  return finish;
}
