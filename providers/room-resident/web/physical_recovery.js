// A cold renderer owns no accepted fitted material. Reconstruct only the
// admitted physical trajectory, on the same room interval, not a posed
// re-cut or a jump to the wall-clock endpoint.
import {H} from './room_fabric.js';
export const recoveryOwner=s=>JSON.stringify([s.roomRevision,s.physicalEpoch,s.actionId||'',s.outfit,s.wardrobeFitScales]);
export class PhysicalRecovery {
 constructor(){this.reset();}
 reset(){this.key=null;this.elapsed=null;this.clock=null;this.requested=null;}
 async sample(current,cold,request){
   const key=recoveryOwner(current);
   if(this.key!==key)this.reset();
   if(!current.actionId||!Number.isFinite(current.physicalElapsed)||current.physicalElapsed<=0||current.paused)return current;
   if(!this.key){
     if(!cold||!current.outfitPatternVersion)return current;
     this.key=key;
   }
   const requested=this.elapsed===null?0:Math.min(current.physicalElapsed,this.elapsed+H);
   const result=await request({roomRevision:current.roomRevision,physicalEpoch:current.physicalEpoch,actionId:current.actionId,physicalElapsed:requested,initial:this.elapsed===null});
   if(result.mode==='unavailable'&&this.elapsed===null){this.reset();if(result.reasonCode==='missing-accepted-body-pose')throw Error(result.reason);return current;}
   const reconstructed=result.mode==='resume'&&this.elapsed===null&&requested===0;
   if((result.mode!=='sample'&&!reconstructed)||!result.state||recoveryOwner(result.state)!==key)throw new DOMException('Physical recovery owner superseded','AbortError');
   const sampled=result.state;
   if(!Number.isFinite(sampled.physicalElapsed)||(reconstructed?
       sampled.physicalElapsed<0||sampled.physicalElapsed>current.physicalElapsed+1e-6||!Array.isArray(sampled.physicalRecoveryPose):
       Math.abs(sampled.physicalElapsed-requested)>1e-6))throw Error('Physical recovery sample clock differs');
   this.clock??=sampled.clock-sampled.physicalElapsed;
   this.requested=sampled.physicalElapsed;
   const pending=reconstructed||sampled.physicalElapsed+1e-6<current.physicalElapsed;
   // The real proposal is one fixed interval or its shorter final remainder.
   // Subtracting server epoch timestamps can round a full interval below H.
   const interval=this.elapsed===null?0:Math.max(0,requested-this.elapsed);
   const step=Math.abs(interval-H)<=1e-6?H:interval;
   // Preserve real observation demands but don't consume a still/video
   // shutter on a prior recovered pose. The owner request remains queued.
   return {...current,...sampled,clock:reconstructed?sampled.clock:this.clock+sampled.physicalElapsed,physicalRecoveryStep:step,
     observer:current.observer,observerVideo:current.observerVideo,viewCapture:pending?null:current.viewCapture,
     shutter:pending?null:sampled.shutter,
     // A video frame (including zero) is a separate shutter in the main loop.
     // The current recording is still owned by the server during replay.
     ...(pending?{recording:null,videoFrame:null}:{}),
     physicalRecoveryPending:pending,physicalRecoveryReconstructed:reconstructed};
 }
 accepted(state){
   if(this.key&&recoveryOwner(state)===this.key&&state.physicalElapsed===this.requested){
     this.elapsed=state.physicalElapsed;
     if(!state.physicalRecoveryPending)this.reset();
   }
 }
}

// An idle physical scene still owns its actual material checkpoint, awake
// or paused. A rejected speculative clock never supersedes that boundary.
export const canRestoreWardrobe=(state,drawn)=>!drawn&&!!state.outfitPatternVersion&&
  !(state.actionId&&Number.isFinite(state.physicalElapsed)&&!state.physicalRecoveryReconstructed);
// A cold service epoch may explicitly restore an older admitted checkpoint.
// The server's recovery receipt binds the exact durable marker and actual
// current revision/epoch/pose; it is not a new accepted physical interval.
export function admittedWardrobeParent(s){
 const q=s?._wardrobeCheckpoint;
 if(!q?.sha256||!Number.isFinite(q.frameClock))return null;
 if(q.physicalEpoch===s.physicalEpoch)return q;
 const r=s._wardrobeRecovery;
 return typeof q.physicalEpoch==='string'&&!!q.physicalEpoch&&typeof s.physicalEpoch==='string'&&!!s.physicalEpoch&&
    (r?.mode==='restored-interactive-wardrobe'||r?.mode==='restored-exact-wardrobe')&&
    !s.actionId&&r.actionId===''&&q.frameElapsed===null&&r.frameElapsed===null&&
    r.revision===s.roomRevision&&r.physicalEpoch===s.physicalEpoch&&
    r.checkpointDigest===q.sha256&&r.frameClock===q.frameClock&&r.patternVersion===s.outfitPatternVersion&&
    r.reconstructionIntervalS===0&&r.advancesResidentTime===false&&
    Number.isFinite(r.bodyError?.maxJointErrorDegrees)&&r.bodyError.maxJointErrorDegrees<=1e-5&&
    Number.isFinite(r.bodyError?.pelvisErrorM)&&r.bodyError.pelvisErrorM<=1e-8?q:null;
}
// A measured disjoint room island does not own the retained body clock.
// With unknown geometry preserve the previous conservative identity.
export function retainedRoomDependencyKey(s,proof){
 const quilt=s.quiltSurface,shop=s.textiles;
 if(typeof proof?.quiltIndependent!=='boolean'||typeof proof?.workshopIndependent!=='boolean')
   return ['unknown',shop?.epoch,shop?.seq,quilt?.seq,s._materialCheckpoint?.digest];
 return [proof.quiltIndependent?['independent-quilt']:['coupled-quilt',quilt?.revision,quilt?.physicalEpoch,quilt?.seq],
         proof.workshopIndependent?['independent-workshop']:['coupled-workshop',shop?.epoch,shop?.seq]];
}
export function retainedIdleMaterialKey(s,roomProof){
  const q=admittedWardrobeParent(s);
  if(!s||s.moving||s.actionId||!s.outfitPatternVersion||!q||
     !Number.isFinite(q.frameClock)||s.fitMotion||s.fitDelta||s.fabricHold||s.fabricOperation||s.textileOperation||
     s.directArticulation||s.directExpression||s.toolContact||s.grip||s.shutter||s.recording||s.videoFrame!=null||
     (Array.isArray(s.fabric)?s.fabric.length:!!s.fabric)||s.quiltSurface?.grip||
     Object.keys(s.textiles?.holds??{}).length)return null;
  // Real body, contact, support, material and numerical-policy identities
  // release the retained boundary. A wall/proposal clock or camera poll does not.
  return JSON.stringify([recoveryOwner(s),q.sha256,q.frameClock,s.portraitDigest,s.silk,s.physicalLOD,s.physicsDevice?.mode,s.physicsDevice?.portableConfigured,
    s.x,s.z,s.yaw,s.posture,s.nativeBodyPose,s.nativeBodyPosture,s.physicalStop,s.jointOffsets,s.phoneHeld,s.phoneLocation,
    s.hair,s.hairSet,s.outfitPatternVersion,s.objects,s.releasedObjects,retainedRoomDependencyKey(s,roomProof),
    s.closetOpen,s.closetSlide,s.lamp,s.ringLight,s.expression,
    s.expressionStrength,s.faceChannels,s.makeup,s.makeupLayers,s.makeupStrokes]);
}
export function terminalPhysicalRejection(error){
 return error?.physicalNumericalRejected===true||error?.convergenceExhausted===true||
   (error?.name==='RangeError'&&Number.isFinite(error.detail?.unresolvedJ)&&error.detail.unresolvedJ>0);
}

// A scheduled sleeping body with no actual physical input can retain its
// exact accepted geometry. Wall/presentation clock and camera demand are
// intentionally not physical input. Real pose, contact, fit, actions or
// material custody changes release this state; no new interval is claimed.
export function dormantBodyKey(s){
 const q=s?._wardrobeCheckpoint;
 if(!s?.sleep?.asleep||s.moving||s.actionId||!s.outfitPatternVersion||!q?.sha256||
    q.physicalEpoch!==s.physicalEpoch||!Number.isFinite(q.frameClock)||
    s.fitMotion||s.fitDelta||s.fabricHold||s.fabricOperation||s.textileOperation||s.directArticulation||s.directExpression||
    s.toolContact||s.grip||s.shutter||s.recording||s.videoFrame!=null||(Array.isArray(s.fabric)?s.fabric.length:!!s.fabric)||s.quiltSurface?.grip||
    Object.keys(s.textiles?.holds??{}).length)return null;
 return JSON.stringify([recoveryOwner(s),q.sha256,q.frameClock,s.portraitDigest,s.silk,s.physicalLOD,s.physicsDevice?.mode,
   s.x,s.z,s.yaw,s.posture,s.nativeBodyPose,
   s.nativeBodyPosture,s.jointOffsets,s.phoneHeld,s.hair,s.hairSet,s.outfitPatternVersion,s.objects,s.textiles?.epoch,
   s.closetOpen,s.closetSlide,s.lamp,s.ringLight,s.expression,s.expressionStrength,s.faceChannels,s.makeup,s.makeupLayers,s.makeupStrokes]);
}

export function dormantAcceptedKey(s){
 const body=dormantBodyKey(s);
 if(!body||(s.silk&&!s.quiltSurface?.settled)||(s.textiles&&!s.textiles.settled))return null;
 return JSON.stringify([body,s._materialCheckpoint?.digest,s.quiltSurface?.seq,s.textiles?.seq]);
}

// Interactive garments.stepTime integrates at most 1/30 s. The passive
// target must use that actual interval, never wall time spent computing.
export const PASSIVE_BODY_INTERVAL=1/30;
export function passiveBodyProposal(state){
 const q=admittedWardrobeParent(state);
 if(!state||state.paused||state.sleep?.asleep||state.actionId||state.moving||
    !state.outfitPatternVersion||!q||
    !Number.isFinite(q.frameClock)||state.fitMotion||state.fitDelta||state.fabricHold||
    state.fabricOperation||state.textileOperation||state.directArticulation||state.directExpression||
    state.toolContact||state.grip||state.shutter||state.recording||state.videoFrame!=null||
    (Array.isArray(state.fabric)?state.fabric.length:!!state.fabric))return state;
 return {...state,clock:q.frameClock+PASSIVE_BODY_INTERVAL,passiveBodyInterval:PASSIVE_BODY_INTERVAL};
}

// Keep source custody unchanged. A historical recovered receipt can be
// retained yet physically current; only an actual settled source/hold with
// identical accepted body clock can be shown as intentionally held.
export function heldSleepingPresentation(state,receipt,source,viewerRevision=source?.roomRevision){
 const q=state?._wardrobeCheckpoint,work=state?.physicalWork;
 return !!(state?.sleep?.asleep&&!state.actionId&&!state.moving&&
   state.rendererWork?.stage==='Accepted sleeping scene retained; no active physical input'&&
   work?.pending===false&&source?.id&&!source.archiving&&viewerRevision===state.roomRevision&&(source.roomRevision===undefined||source.roomRevision===viewerRevision)&&
   Number.isFinite(receipt?.bodyClock)&&receipt.bodyClock===source.clock&&
   receipt.bodyClock===q?.frameClock&&receipt.bodyClock===work.lastAccepted?.bodyClock&&
   (!state.silk||state.quiltSurface?.settled)&&!state.quiltSurface?.grip);
}
export const pendingPhysicalWork=state=>state?.physicalWork?.pending===undefined?
  ['physical','preparing','loading'].includes(state?.rendererWork?.phase):state.physicalWork.pending===true;

// A fitted passive proposal owns its material interval by the exact
// accepted wardrobe parent. Rejected/repeated or capture-only samples
// cannot supply a different dt through renderer presentation history.
export function acceptedPassiveInterval(state,time){
 const q=admittedWardrobeParent(state),proposal=state?.passiveBodyInterval;
 if(!q||state.paused||state.sleep?.asleep||
    state.actionId||state.moving||state.physicalRecoveryReconstructed||state.physicalRecoveryPending||
    state.fitMotion||state.fitDelta||state.fabricHold||state.fabricOperation||state.textileOperation||
    state.directArticulation||state.directExpression||state.toolContact||state.grip||
    state.shutter||state.recording||state.videoFrame!=null||
    !Number.isFinite(q.frameClock)||!Number.isFinite(proposal)||!(proposal>0)||
    !Number.isFinite(time)||time!==state.clock||time!==q.frameClock+proposal)return null;
 const elapsed=time-q.frameClock;
 return elapsed>0?elapsed:null;
}
