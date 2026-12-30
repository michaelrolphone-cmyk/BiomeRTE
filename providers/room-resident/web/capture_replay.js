// Runs in the private studio only. Each distinct accepted boundary replaces
// all time-dependent data. Keep immutable rig assets and exact repeated
// exposures resident without transporting velocity or pose across shutters.
import {restorePhysical,cutOrigin} from './host_checkpoint.js';
import {bindCaptureRig,refineCaptureMaterial} from './capture_material.js';
import {refineCaptureContact} from './capture_contact.js';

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

export function captureReplay({job,body,room,load}){
  const manifest=job.capturePhysical;
  const keyframes=new Set(job.rawReplay?(job.traceIndices??[]):(job.rayKeyframes??manifest.indices??[0]));
  let held;
  return async (index,{retainedOnly=false}={})=>{
    const row=manifest.frames[index],begin=performance.now();
    requireScene(row&&row.frame===index,manifest.reason||'missing capture boundary');
    const reuse=held?.digest===row.digest;
    if(reuse){
      requireScene(row.bytes===held.bytes&&matches(held.scene,row,manifest.requestId),'held shutter identity');
    }else{
      const scene=await readExposure(load,manifest,index);
      const {physical,state,camera}=scene;
      requireScene(camera.lens===job.lens&&state.portraitDigest==job.portraitDigest,'changed cast or camera');
      const origin=cutOrigin(physical,state);
      const native=physical.payload.body.native,cloth=native?.garments?.textiles;
      const pattern=cloth?.pattern??(cloth?.format==='wardrobe-physical/1'?cloth:null);
      const binding=JSON.stringify([state.portraitDigest,state.physicalEpoch,state.outfit,
        state.outfitPatternVersion,state.wardrobeFitScales,state.hair,native?.currentHair,
        native?.currentLayers,cloth?.signature,cloth?.inventory,pattern?.signature,pattern?.cut,
        (pattern?.entries??pattern?.anchor?.entries)?.map(e=>[e.itemId,e.material,e.draft])]);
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
    const result={camera:held.camera,state:held.state};
    if(!keyframes.has(index))return result;
    if(retainedOnly){
      // This packet represents the restored accepted shutter boundary alone.
      // No material/contact refinement is claimed and no clock is advanced.
      result.proof={version:1,status:'incomplete',requestId:manifest.requestId,
        frame:index,sourceFrame:row.sourceFrame,clock:row.clock,capturedAt:row.capturedAt,digest:row.digest,
        material:{status:'retained-source'},contact:{status:'retained-source'},
        reused:false,refinementMs:performance.now()-begin};
      return result;
    }
    const reused=!!held.refined;
    if(!reused){
      const ctx={body,room,state:held.state};
      const material=refineCaptureMaterial(ctx);
      requireScene(material.status==='resolved',material.reason||'material acceptance');
      const contact=refineCaptureContact({...ctx,skin:material.skin,articles:material.articles});
      requireScene(contact.status==='resolved',contact.reason||'skin or hair contact');
      held.refined={material,contact};
    }
    result.proof={...held.refined,version:1,status:'resolved',requestId:manifest.requestId,
      frame:index,sourceFrame:row.sourceFrame,clock:row.clock,capturedAt:row.capturedAt,digest:row.digest,
      reused,refinementMs:performance.now()-begin};
    return result;
  };
}
