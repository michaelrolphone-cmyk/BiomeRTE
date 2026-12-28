// One physical generator, two execution paths. Native IPC suspends the
// exact current trial and resumes its actual state; no replay, speculative
// frame publication, duplicate contact, or alternate physical solver.
export function runPhysicalSync(steps,solve){
 let r=steps.next();
 while(!r.done){
   let solution;
   try{
     const {matrix,rhs}=r.value;
     solution=solve?.(matrix,rhs)??null;
     if(solution&&typeof solution.then==='function')throw TypeError('Asynchronous contact requires the awaited physical path');
   }catch(error){r=steps.throw(error);continue;}
   r=steps.next(solution);
 }
 return r.value;
}
export async function runPhysicalAsync(steps,solve){
 let r=steps.next();
 while(!r.done){
   let solution;
   try{if(r.value?.kind==="local-physical-trial")solution=await r.value.promise;else{const {matrix,rhs}=r.value;solution=solve?await solve(matrix,rhs):null;}}
   catch(error){r=steps.throw(error);continue;}
   r=steps.next(solution);
 }
 return r.value;
}

// Only the authoritative coordinator drains a suspended scene. A native
// linear solve has its own driver above and must never be mistaken for a yield.
export function* resultOf(value){
 return value?.next?yield* value:value;
}
export function immediate(steps){
 const result=steps.next();
 if(!result.done)throw Error('Unexpected suspension in synchronous scene');
 return result.value;
}
const resume=()=>globalThis.scheduler?.yield?.()??new Promise(resolve=>setTimeout(resolve,0));

// One writer owns the numerical journal. Yield to presentation and I/O only.
export async function runScene(makeSteps,present,now=()=>performance.now(),pause=resume){
 let deadline=now()+8;
 const steps=makeSteps(()=>now()>=deadline);
 let next=steps.next();
 while(!next.done){
   try{
     if(next.value?.kind==='textile-session'||next.value?.kind==='local-physical-trial'){
       // Remote candidate computation leaves the local physical journal
       // untouched. Keep observer/state polling responsive without publishing
       // a new eye/phone sample before this body/cloth frame is accepted.
       let settled=false,value,error;const done=Promise.resolve(next.value.promise).then(v=>{value=v;settled=true;},e=>{error=e;settled=true;});
       while(!settled){await Promise.race([done,new Promise(r=>setTimeout(r,1000/30))]);if(!settled)await present?.({remotePending:true});}
       if(error)throw error;
       deadline=now()+8;next=steps.next(value);continue;
     }
     if(next.value?.kind==='accepted-material'){
       // This generator is suspended after a successful complete physical interval.
       // The overall body/room frame remains pending: no tactile/action receipt here.
       await present?.({remotePending:true,acceptedBoundary:true,quilt:next.value.quilt,checkpoint:next.value.checkpoint});
       await pause();deadline=now()+8;next=steps.next();continue;
     }
     if(next.value!==undefined)throw Error('Unexpected native solve in scene');
     await pause();
     await present?.();
   }catch(error){
     // Throw through the suspended trial so stepClothSteps restores its journal.
     steps.throw(error);
     throw error;
   }
   deadline=now()+8;
   next=steps.next();
 }
 return next.value;
}

// A new observation clock alone does not invalidate the measured pose.
// Replacement geometry, ownership or a newer saved checkpoint does.
// The existing cross-clock contact report does not necessarily contain an
// accepted:true field. A real accepted reaction is evidenced by its measured
// correction/impulse/contact, not by truthiness of an optional flag.
export function retainedRigReaction(report){
 return !!report&&report.accepted!==false&&['maxCorrectionM','vertexFace','edgeEdge','normalImpulseNs','uncertain','energyChangeJ'].some(k=>Number.isFinite(report[k])&&report[k]!==0);
}
export function sceneVersion(s,quiltSeq=0,shopSeq=0){
 const key=o=>JSON.stringify([o.roomRevision,o.physicalEpoch,o.actionId||'',o.portraitDigest,
   o.silk,o.outfit,o.wardrobeFitScales,o.objects,o.textiles?.epoch]);
 const initial=key(s),quilt=Math.max(quiltSeq,s.quiltSurface?.seq??0),shop=Math.max(shopSeq,s.textiles?.seq??0);
 return other=>key(other)===initial&&(other.quiltSurface?.seq??0)<=quilt&&
   (other.textiles?.seq??0)<=shop&&!(s.actionId&&other.physicalElapsed<s.physicalElapsed);
}
