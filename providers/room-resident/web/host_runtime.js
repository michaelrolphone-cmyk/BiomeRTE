// Loopback only. A solve may publish several accepted material prefixes. No
// control-plane request (including checkpoint replication) is awaited here.
import {capturePhysical,restorePhysical,cutOrigin} from './host_checkpoint.js';
import {withHostedRigRestore} from './garments.js';

export function executionRuntime(api,renderer,metrics){
  const gl=renderer.getContext(),debug=gl.getExtension('WEBGL_debug_renderer_info');
  const device=debug?gl.getParameter(debug.UNMASKED_RENDERER_WEBGL):null;
  const send=(path,value)=>api('/host/'+path,{method:'POST',signal:AbortSignal.timeout(90000),
    headers:{'Content-Type':'application/json'},body:JSON.stringify(value)});
  let boundary=0,restored=false;
  return {
    // Report the live WebGL adapter before the first expensive body solve.
    // A device receipt is neither an accepted frame nor a restored state.
    announce(){return send('device',{device})},
    async prepare(room,body,s){
      if(!s.execution?.restore||restored)return;
      // Bind this exact rig and topology before importing history. No warmup
      // measurement or presentation is published, even if binding fails.
      const packet=await (await api('/host/restore',{signal:AbortSignal.timeout(90000)})).json();
      const origin=cutOrigin(packet,s);
      let receipt;
      if(origin){
        const setup={...s,physicalLOD:{mode:'full',skinLOD:false},execution:{...s.execution,cutOrigin:origin}};
        receipt=await withHostedRigRestore(body,setup,async()=>{
          room.prepareCapture(s);
          return restorePhysical({room,body,state:s,captureOnly:!!s.execution.retainedFixture,privateInitial:true},packet);
        });
      }else{
        await body.updateAsync(s,s.clock);
        await room.updateAsync(s,s.execution.simulationTime?{wall:s.clock}:s.clock,body.fabricBody,!!s.silk,()=>{});
        receipt=await restorePhysical({room,body,state:s,privateInitial:true},packet);
      }
      // The temporary mounted-rig restore scope is already released.
      // The next physical boundary uses the ordinary live solver.
      await send('restored',{receipt,device});
      restored=true;
    },
    async complete(room,body,s){
      const now=performance.now(),save=s.execution.save;
      const physical=save?await capturePhysical({room,body,state:s}):null;
      const captureMs=performance.now()-now;
      const {updateMs,senseMs,bodyMs,materialMs,drawMs,encodedMs,physicsYields,eyes,phone,draws,jpegs,independent}=metrics;
      const packet={frame:s.execution.frame,actionId:s.actionId,revision:s.roomRevision,
        clock:s.clock,materialClock:room.quiltPhysics.materialClock,device,
        metrics:{updateMs,senseMs,bodyMs,materialMs,drawMs,encodedMs,physicsYields,captureMs,
          eyes,phone,draws,jpegs,independent},physical};
      const result=await send('complete',packet);
      // Drain may arrive during the solve. The host has not committed
      // this boundary yet. Capture this exact state before advancing.
      if(!physical&&(await result.json()).capture){
        const started=performance.now();
        packet.physical=await capturePhysical({room,body,state:s});
        packet.metrics.captureMs=performance.now()-started;
        await send('complete',packet);
      }
      boundary=s.execution.frame;
    },
    async failure(error){
      const calls=String(error.stack||'').split('\n').slice(1,7).map(line=>
        line.trim().match(/^at ([a-zA-Z0-9_$.]+) /)?.[1]||'anonymous');
      await send('failure',{boundary,name:error.name,message:String(error.message).slice(0,300),calls}).catch(()=>{});
    }
  };
}
