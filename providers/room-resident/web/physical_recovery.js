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
 const q=state?._wardrobeCheckpoint,proposal=state?.passiveBodyInterval;
 if(!q?.sha256||q.physicalEpoch!==state.physicalEpoch||state.paused||state.sleep?.asleep||
    state.actionId||state.moving||state.physicalRecoveryReconstructed||state.physicalRecoveryPending||
    state.fitMotion||state.fitDelta||state.fabricHold||state.fabricOperation||state.textileOperation||
    state.directArticulation||state.directExpression||state.toolContact||state.grip||
    state.shutter||state.recording||state.videoFrame!=null||
    !Number.isFinite(q.frameClock)||!Number.isFinite(proposal)||!(proposal>0)||
    !Number.isFinite(time)||time!==state.clock||time!==q.frameClock+proposal)return null;
 const elapsed=time-q.frameClock;
 return elapsed>0?elapsed:null;
}
