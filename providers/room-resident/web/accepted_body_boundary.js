import {encodePhysicalValue,decodePhysicalValue,checkpointMesh,installCheckpointMesh} from './host_checkpoint.js';
// Body/physiology phase is an accepted simulation coordinate, not the
// changing wall-time presentation target. One existing durable body blob
// is held in memory; no additional geometry snapshot is made per retry.
export const BODY_HORIZON=1/30; // existing fitted garment stepTime upper interval
export class AcceptedBodyBoundary {
 constructor(){this.parent=null;}
 remember(raw,state,time,small){
   if(typeof raw!=="string"||!Number.isFinite(time))return false;
   this.parent={raw,state,time,small};
   return true;
 }
 target(state,cursor=this.parent){
   if(state.wardrobeCheckpoint)return {time:state.wardrobeCheckpoint.controller?.previousTime??state.clock,state};
   if(!cursor||!Number.isFinite(cursor.time))return {time:state.clock,state};
   const before=cursor.state,elapsed=state.physicalElapsed;
   const sameAction=!!state.actionId&&state.actionId===before?.actionId;
   const delta=sameAction&&Number.isFinite(before.physicalElapsed)&&Number.isFinite(elapsed)?elapsed-before.physicalElapsed:
     state.actionId&&Number.isFinite(elapsed)?elapsed:null;
   // A positive admitted action interval retains its sample horizon. A
   // passive or held pose advances physiological phase only by the
   // existing bounded material horizon, never by a fresh wall delay.
   const dt=delta>0?Math.min(BODY_HORIZON,delta):BODY_HORIZON;
   const time=cursor.time+dt;
   // For passive frames the body and room own the same physical target
   // clock. Active action clock remains the server's admitted trajectory
   // identity; its physiological phase is separate.
   return {time,state:state.actionId?state:{...state,clock:Number.isFinite(before?.clock)?before.clock+dt:time}};
 }
 rollback(restore){
   if(!this.parent)return false;
   restore(this.parent);return true;
 }
}

export function sameJointBoundary(receipt,state,wardrobe,quiltSeq,shopSeq){
  return !!receipt&&receipt.revision===state.roomRevision&&receipt.physicalEpoch===state.physicalEpoch&&
    receipt.actionId===(state.actionId||'')&&receipt.wardrobeSha===wardrobe.sha256&&
    receipt.frameClock===wardrobe.frame.clock&&receipt.frameElapsed===wardrobe.frame.elapsed&&
    receipt.quiltSeq===(quiltSeq??null)&&receipt.shopSeq===(shopSeq??null);
}
export class JointBoundary{
  constructor(){this.parent=null;}
  acknowledge({receipt,state,wardrobe,quiltSeq,shopSeq,raw,roomJournal,phase,poseAt}){
    if(!sameJointBoundary(receipt,state,wardrobe,quiltSeq,shopSeq)||typeof raw!=='string'||!roomJournal||!Number.isFinite(phase))
      throw new RangeError('Joint physical receipt does not match local boundary');
    this.parent={receipt,state,raw,roomJournal,phase,poseAt};
    return this.parent;
  }
}

export function captureRoomJournal(room,wall=performance.now()/1000){
  return encodePhysicalValue({wall,quilt:room.quiltPhysics.checkpoint(checkpointMesh),
    textiles:room.textiles.checkpoint(checkpointMesh)});
}
export function restoreRoomJournal(room,parent,wall=performance.now()/1000){
  const journal=decodePhysicalValue(parent.roomJournal),shift=wall-journal.wall;
  room.textiles.restoreCheckpoint(journal.textiles,installCheckpointMesh,0,shift);
  room.quiltPhysics.restoreCheckpoint(journal.quilt,parent.state,installCheckpointMesh,0);
  if(room.quiltPhysics.sequence!==(parent.receipt.quiltSeq??0)||
     (room.textiles.shop?.seq??null)!==parent.receipt.shopSeq)
    throw Error('Joint material sequence differs');
}

// Owner/revision may have changed without publishing any newer physical
// state. The renderer may restore its local parent, then sample that new
// owner. Any changed durable body or material boundary instead requires
// a cold authoritative rebind (never a rewind).
export function sameDurableParent(a,b){
  return !!a&&!!b&&['wardrobeSha','frameClock','frameElapsed','materialDigest','quiltSeq','shopSeq'].every(k=>a[k]===b[k]);
}
