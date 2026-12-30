// Runs in the private studio only. Each distinct accepted boundary replaces
// all time-dependent data. Keep immutable rig assets and exact repeated
// exposures resident without transporting velocity or pose across shutters.
import {restorePhysical,cutOrigin} from './host_checkpoint.js';
import {bindCaptureRig,refineCaptureMaterial,presentMaterialAnchor} from './capture_material.js';
import {refineCaptureContact} from './capture_contact.js';
import {uploadCapturedGroom} from './portrait_hair.js';

const requireScene=(ok,detail)=>{if(!ok)throw Error('Unresolved capture refinement: '+detail)};

function matches(scene,ref,requestId){
  const camera=scene.camera,c=ref.camera;
  return scene.version===1&&scene.requestId===requestId&&scene.frame===ref.sourceFrame&&
    scene.capturedAt===ref.capturedAt&&scene.state.clock===ref.clock&&
    scene.state.portraitDigest==ref.portraitDigest&&scene.state.roomRevision===ref.roomRevision&&
    ['lens','fov','near','far','focus'].every(k=>camera[k]===c[k])&&
    c.matrix.length===16&&c.matrix.every((n,i)=>camera.matrix[i]===n);
}

export async function readExposure(load,manifest,index){
  const ref=manifest.frames[index];
  requireScene(manifest.version===1&&ref?.frame===index&&/^[0-9a-f]{64}$/.test(ref.digest),
    manifest.reason||'missing accepted scene');
  const bytes=await load('/physical/'+ref.digest);
  requireScene(bytes.byteLength===ref.bytes,'snapshot size');
  const sum=new Uint8Array(await crypto.subtle.digest('SHA-256',bytes));
  requireScene(Array.from(sum,x=>x.toString(16).padStart(2,'0')).join('')===ref.digest,'snapshot digest');
  const scene=JSON.parse(new TextDecoder().decode(bytes));
  requireScene(matches(scene,ref,manifest.requestId),'shutter identity');
  return scene;
}

// Keep the exact private guide endpoints for the one solved future keyframe.
// Snapshot readback verifies its original guide history before this restore.
function groomEndpoint(body,saved){
  const {hair}=body.captureSimulation().sim;
  const groups=hair.groups.filter(group=>group.on&&group.it.o.visible);
  if(!saved)return groups.map(({it,groom})=>({layer:it.k,guides:groom.guides.map(g=>
    ({id:g.id,p:g.p.slice(),prev:g.prev.slice()}))}));
  requireScene(groups.length===saved.length,'keyframe guide count');
  groups.forEach((group,i)=>{
    const row=saved[i];
    requireScene(group.it.k===row.layer&&group.groom.guides.length===row.guides.length,'keyframe hair layer');
    group.groom.guides.forEach((g,j)=>{
      const q=row.guides[j];
      requireScene(g.id===q.id&&g.p.length===q.p.length,'keyframe hair binding');
      g.p.set(q.p);g.prev.set(q.prev);
    });
    uploadCapturedGroom(group,hair);
  });
  body.refreshPresentation();
}

export function captureReplay({job,body,room,load}){
  const keyframes=new Set(job.rawReplay?(job.traceIndices??[]):(job.rayKeyframes??job.capturePhysical.indices??[0]));
  const intervals=new Map(),needed=new Set(),frames=job.capturePhysical.frames;
  const indices=[...keyframes].sort((a,b)=>a-b);
  // No interpolation buffers for stills, adjacent exposures, or intervals
  // containing only held endpoints. Clocks are physical time, not slot IDs.
  for(let i=1;i<indices.length;i++){
    const a=indices[i-1],b=indices[i],l=frames[a],r=frames[b];
    if(!l||!r||l.roomRevision!==r.roomRevision||!(l.clock<r.clock))continue;
    if(frames.slice(a+1,b).some(f=>f&&l.clock<f.clock&&f.clock<r.clock)){
      intervals.set(a,b);needed.add(l.digest);needed.add(r.digest);
    }
  }
  let held,left,right;
  async function mount(manifest,index,{owner=false,restore=false,withinBinding=null}={}){
    const row=manifest.frames[index];
    requireScene(manifest.version===1&&row&&row.frame===index,manifest.reason||'missing capture boundary');
    const reuse=!restore&&held?.digest===row.digest;
    if(reuse){
      requireScene(row.bytes===held.bytes&&matches(held.scene,row,manifest.requestId),'held shutter identity');
    }else{
      const scene=await readExposure(load,manifest,index);
      const {physical,state,camera}=scene;
      requireScene((owner||camera.lens===job.lens)&&state.portraitDigest==job.portraitDigest,'changed cast or camera');
      const origin=cutOrigin(physical,state);
      const native=physical.payload.body.native,cloth=native?.garments?.textiles;
      const pattern=cloth?.pattern??(cloth?.format==='wardrobe-physical/1'?cloth:null);
      const binding=JSON.stringify([state.portraitDigest,state.physicalEpoch,state.outfit,
        state.outfitPatternVersion,state.wardrobeFitScales,state.hair,native?.currentHair,
        native?.currentLayers,cloth?.signature,cloth?.inventory,pattern?.signature,pattern?.cut,
        (pattern?.entries??pattern?.anchor?.entries)?.map(e=>[e.itemId,e.material,e.draft])]);
      // Do not rebuild an entirely different cast ahead of its own slot.
      if(withinBinding!==null&&withinBinding!==binding)return null;
      // Reuse only the immutable enrollment. Every new exposure replaces
      // the material, pose and contacts, even when the rig is identical.
      if(held?.binding!==binding){
        const setup={...state,physicalLOD:{mode:'full',skinLOD:false},
          execution:{...state.execution,cutOrigin:origin}};
        if(body.captureSimulation?.()?.sim)await bindCaptureRig(body,setup);
        else await body.updateAsync(setup,state.clock);
      }
      room.prepareCapture(state);
      await restorePhysical({body,room,state,captureOnly:true,wall:physical.payload.wall},physical);
      const {physical:discard,...identity}=scene;
      held={digest:row.digest,camera,state,binding,bytes:row.bytes,scene:identity};
    }
    return reuse;
  }
  function solve(){
    const ctx={body,room,state:held.state};
    const material=refineCaptureMaterial({...ctx,videoAnchor:needed.has(held.digest)});
    requireScene(material.status==='resolved',material.reason||'material acceptance');
    const contact=refineCaptureContact({...ctx,skin:material.skin,articles:material.articles});
    requireScene(contact.status==='resolved',contact.reason||'skin or hair contact');
    held.refined={material,contact};
  }
  function interpolate(row){
    const ctx={body,room,state:held.state};
    if(held.binding!==left.binding||held.binding!==right.binding)return 'discontinuity';
    const t=(row.clock-left.clock)/(right.clock-left.clock);
    const sample=refineCaptureMaterial({...ctx,between:{left:left.anchor,right:right.refined.material.anchor,t}});
    if(sample.status!=='interpolated')return sample.status;
    const contact=refineCaptureContact({...ctx,skin:sample.skin,articles:sample.articles});
    if(contact.status!=='resolved')return 'guide-rejected';
    sample.draw();
    return 'interpolated';
  }
  return async (index,{retainedOnly=false,ownerManifest=null}={})=>{
    const manifest=ownerManifest??job.capturePhysical;
    const row=manifest.frames[index],begin=performance.now();
    requireScene(row&&row.frame===index,manifest.reason||'missing capture boundary');
    const key=keyframes.has(index),moving=intervals.size>0&&!ownerManifest&&!retainedOnly;
    if(moving&&left&&left.roomRevision!==row.roomRevision)left=null;
    // Look ahead at most one interval, and only for a distinct recorded
    // intermediate source. An exact hold never anticipates a later pose.
    if(moving&&!key&&left&&!right&&row.digest!==held?.digest&&left.clock<row.clock){
      const next=manifest.frames[left.next];
      if(next&&row.clock<=next.clock&&left.roomRevision===row.roomRevision&&row.roomRevision===next.roomRevision){
        if(await mount(manifest,left.next,{withinBinding:left.binding})===null)left=null;
        else{
          if(!held.refined)solve();
          right={...next,binding:held.binding,refined:held.refined,groom:groomEndpoint(body),
            elapsed:performance.now()-begin,interpolated:0,retained:0,interpolationMs:0};
        }
      }
    }
    const reusedSource=await mount(manifest,index,{owner:!!ownerManifest,restore:retainedOnly&&!!held?.refined});
    const result={camera:held.camera,state:held.state};
    const prefetched=moving&&right?.digest===row.digest;
    if(prefetched&&!held.refined){
      requireScene(held.binding===right.binding,'keyframe binding');
      presentMaterialAnchor(body,room,right.refined.material.anchor);
      groomEndpoint(body,right.groom);
      held.refined=right.refined;
    }
    if(!key){
      if(moving&&left&&right&&!prefetched&&!reusedSource){
        const started=performance.now();
        const status=row.roomRevision===left.roomRevision&&row.clock>left.clock&&row.clock<right.clock?
          interpolate(row):'discontinuity';
        // Never publish a trial as an accepted keyframe. On a cut or a
        // failed contact/energy test leave this exact restored source drawn.
        if(status==='guide-rejected')await mount(manifest,index,{restore:true});
        if(status==='discontinuity')left=null;
        if(status==='interpolated')right.interpolated++;else right.retained++;
        right.interpolationMs+=performance.now()-started;
        held.interpolation=status;
      }
      // Derived fibre instances are deliberately excluded from checkpoints.
      // Rebuild from this pose, never from the lookahead's solved hair.
      if(!reusedSource&&!prefetched&&held.interpolation!=='interpolated')body.refreshPresentation?.();
      if(held.interpolation)result.interpolation=held.interpolation;
      return result;
    }
    if(retainedOnly){
      if(!reusedSource)body.refreshPresentation?.();
      // This packet represents the restored accepted shutter boundary alone.
      // No material/contact refinement is claimed and no clock is advanced.
      result.proof={version:1,status:'incomplete',requestId:manifest.requestId,
        frame:index,sourceFrame:row.sourceFrame,clock:row.clock,capturedAt:row.capturedAt,digest:row.digest,
        material:{status:'retained-source'},contact:{status:'retained-source'},
        reused:false,refinementMs:performance.now()-begin};
      return result;
    }
    const reused=!!held.refined&&!prefetched;
    if(!held.refined)solve();
    const elapsed=prefetched?right.elapsed:0;
    if(moving){
      if(prefetched)Object.assign(held.refined.material,{interpolatedSources:right.interpolated,
        retainedSources:right.retained,lookaheadMs:right.elapsed,interpolationMs:right.interpolationMs});
      left=intervals.has(index)?{...row,anchor:held.refined.material.anchor,binding:held.binding,next:intervals.get(index)}:null;
      right=null;
    }
    result.proof={...held.refined,version:1,status:'resolved',requestId:manifest.requestId,
      frame:index,sourceFrame:row.sourceFrame,clock:row.clock,capturedAt:row.capturedAt,digest:row.digest,
      reused,refinementMs:performance.now()-begin+elapsed};
    return result;
  };
}
