// The live renderer only copies an accepted boundary. No solver call, pose
// change, draw override or restore is permitted on this side of the shutter.
import {capturePhysical,completedCaptureBoundary} from './host_checkpoint.js';

// Explicit scene-only projection, excluding the handset, resident memory,
// credentials, conversations, transient UI state and inference settings.
const stateKeys=(`x z yaw distance posture phoneHeld ringPhoneMix closetOpen closetSlide outfit outfitPatternVersion wardrobeFitScales
 hair hairSet hairPins hairContactPlaced headGravity environmentAirflow makeup room roomRevision lamp hour clock portrait portraitDigest silk objects grip quiltSurface
 textiles platform motionTrack ringLight roomInventoryVersion toolContact expression expressionStrength
 faceChannels makeupLayers makeupStrokes jointOffsets nativeBodyPose nativeBodyPosture action target
 actionId progress moving walkSegment joints directArticulation directExpression policyBodyPose performed
 sequence motor hairMotion fitDelta fitHand fitMotion roomTarget lampTarget expressionTarget
 expressionStrengthTarget faceChannelsTarget makeupTarget makeupLayersTarget makeupStrokesTarget touch
 physicalEpoch physicalElapsed fabricHold fabricOperation textileOperation gripPhaseId physicalFrame
 physicalStop lipRig jointAngles phoneLocation pose releasedObjects heldObject heldObjects objectHolds directRoom captureKind lens constructedWardrobe wardrobeFit`).split(/\s+/);

export function freezeScene({body,room,state,camera,requestId,lens,frame=0,capturedAt=Date.now()/1000,focus,recordingApi,acceptedCaptureBoundary=null,wardrobeReference=null}){
  if(!completedCaptureBoundary(room,body,acceptedCaptureBoundary)||state.physicalRecoveryPending||state.physicalRecoveryReconstructed)
    throw Error('No completed physical boundary');
  camera.updateWorldMatrix(true,false);
  const sourceResolution=structuredClone(body.inspectPhysicalLOD?.()??null);
  const shot={lens,matrix:camera.matrixWorld.toArray(),fov:camera.fov,near:camera.near,far:camera.far,
    focus:focus??camera.focus};
  const copy=structuredClone(Object.fromEntries(stateKeys.filter(k=>Object.hasOwn(state,k)).map(k=>[k,state[k]])));
  if(state.execution)copy.execution={simulationTime:state.execution.simulationTime,frame:state.execution.frame};
  // Dispatch the small marker before serializing or compressing the mesh.
  // Bind the eventual upload to this exact accepted clock and camera.
  const uploadId=recordingApi?Array.from(crypto.getRandomValues(new Uint8Array(16)),b=>b.toString(16).padStart(2,'0')).join(''):null;
  const marker=recordingApi?.('/api/capture-physical',{method:'PUT',signal:AbortSignal.timeout(180000),
    headers:{'Content-Type':'application/json','X-Capture-Stage':'pending'},
    body:JSON.stringify({requestId,frame,capturedAt,uploadId,camera:shot,
      state:{clock:copy.clock,actionId:copy.actionId,portraitDigest:copy.portraitDigest,roomRevision:copy.roomRevision}})});
  // capturePhysical serializes synchronously, before its returned promise
  // can yield to the next live solve. Never retain pointers to solver meshes.
  return Promise.all([capturePhysical({body,room,state:copy,captureOnly:true,acceptedCaptureBoundary,wardrobeReference}),marker]).then(([physical])=>({
    version:1,requestId,frame,capturedAt,state:copy,camera:shot,physical,sourceResolution,...(uploadId?{uploadId}:{})
  }));
}

export async function storeScene(api,boundary){
  const scene=await boundary;
  const stream=new Blob([JSON.stringify(scene)]).stream().pipeThrough(new CompressionStream('gzip'));
  const body=await new Response(stream).blob();
  const response=await api('/api/capture-physical',{method:'PUT',body,signal:AbortSignal.timeout(180000)});
  const receipt=await response.json();
  if(receipt.requestId!==scene.requestId||receipt.frame!==scene.frame||receipt.clock!==scene.state.clock||!receipt.digest)
    throw Error('Missing accepted exposure receipt');
  return receipt;
}
