// The supervisor passes only blocking descriptors connected to the pinned
// device process. The numerical worker never executes a path from a request.
import {readSync,writeSync,closeSync} from 'node:fs';
import {endianness} from 'node:os';
const MAGIC=0x31564754, STRIDE=33;
const devices=['portable','metal','cuda'];

function transfer(fd,buffer,write) {
  let offset=0;
  while(offset<buffer.length) {
    const n=(write?writeSync:readSync)(fd,buffer,offset,buffer.length-offset);
    if(!n)throw Error('Disconnected accelerator');
    offset+=n;
  }
}
function flatten(root,items) {
  if(!root)return;
  const i=items.length;
  items.push({node:root,next:0});
  if(root.left){flatten(root.left,items);flatten(root.right,items);}
  items[i].next=items.length;
}
function put(a,i,b,order,next) {
  a[i]=b.x0;a[i+1]=b.x1;a[i+2]=b.y0;a[i+3]=b.y1;
  a[i+4]=b.z0;a[i+5]=b.z1;a[i+6]=order;a[i+7]=next;
}
function overlaps(a,b) {
  return a.x0<=b.x1&&b.x0<=a.x1&&a.y0<=b.y1&&b.y0<=a.y1&&a.z0<=b.z1&&b.z0<=a.z1;
}
// Cheap CPU oracle in the original preorder, also used on overflow. Both
// leaves and internal nodes retain the original primitive and order fields.
function exact(nodes,root,box,min) {
  const hits=[];
  for(let i=root,end=nodes[root].next;i<end;) {
    const p=nodes[i];
    if(p.node.order>min&&overlaps(box,p.box)) {
      if(p.node.left){i++;continue;}
      hits.push(i);
    }
    i=p.next;
  }
  return hits;
}
// Prove that every gap before, between and after the returned leaves is
// excluded. Skip a whole subtree only on the same Float64 separation or
// order test as scanPacked. A missing warm result must never delete contact.
function certifyGaps(nodes,root,box,min,hits) {
  let i=root;
  for(let j=0;j<=hits.length;j++){
    const end=j<hits.length?hits[j]:nodes[root].next;
    while(i<end){
      const p=nodes[i];
      if(p.node.order<=min||!overlaps(box,p.box)){
        if(p.next>end)throw Error('Inconsistent candidate subtree');
        i=p.next;
      }else{
        if(!p.node.left)throw Error('Incomplete ordered candidates');
        i++;
      }
    }
    i=end+1;
  }
}
export function candidateDevice(env=process.env) {
  if(!env.TEXTILE_GPU_DEVICE||endianness()!=='LE')return null;
  const device=devices.indexOf(env.TEXTILE_GPU_DEVICE);
  const reader=Number(env.TEXTILE_GPU_READ_FD),writer=Number(env.TEXTILE_GPU_WRITE_FD);
  if(device<0||![reader,writer].every(n=>Number.isInteger(n)&&n>2)||reader===writer)return null;
  const force=env.TEXTILE_GPU_POLICY==='benchmark';
  const stats={device:devices[device],policy:force?'benchmark':'auto',calls:0,queries:0,overflow:0,
    conservativeExtras:0,verifiedQueries:0,cpuDecisions:0,errors:0,kernelMs:0,nativeMs:0,boundaryMs:0};
  let input=Buffer.alloc(0),output=Buffer.alloc(0),disabled=false;
  const cache=new WeakMap(),policy=new Map(),header=Buffer.alloc(32);
  function scan(a,b,edges,cover) {
    if(disabled||!b.triTree||edges&&!b.edgeTree)return null;
    const pointCount=a.points.length,Q=pointCount+(edges?a.edges.length:0);
    if(!Q)return null;
    // Separate retained covers from immediate contacts. An expensive probe
    // cannot permanently win a bucket by timing only device kernel events.
    const key=[cover,edges,Math.floor(Math.log2(Q)),Math.floor(Math.log2(b.tris.length||1))].join('/');
    let rate=policy.get(key);
    if(!force&&rate?.cpu){
      // The first request may compile the pipeline. Retry once warm, then
      // exponentially back off on a losing workload, up to one in 512.
      if(++rate.deferred<rate.retry){stats.cpuDecisions++;return null;}
    }
    const start=performance.now();
    try{
      let tree=cache.get(b.triTree);
      if(!tree||tree.edgeTree!==b.edgeTree) {
        const nodes=[];flatten(b.triTree,nodes);
        tree={nodes,split:nodes.length,edgeTree:b.edgeTree};
        flatten(b.edgeTree,nodes);cache.set(b.triTree,tree);
      }
      const {nodes,split}=tree,N=edges?nodes.length:split;
      const size=16+64*(Q+N),resultSize=Q*STRIDE*4;
      if(size+resultSize>64*1024*1024)return null;
      if(input.length<size)input=Buffer.alloc(size);
      if(output.length<resultSize)output=Buffer.alloc(resultSize);
      const fields=new Float64Array(input.buffer,input.byteOffset+16,(Q+N)*8);
      input.writeUInt32LE(MAGIC);input.writeUInt32LE(Q,4);
      input.writeUInt32LE(N,8);input.writeUInt32LE(STRIDE,12);
      const obj=i=>i<pointCount?a.points[i]:a.edges[i-pointCount];
      for(let i=0;i<Q;i++){
        const q=obj(i);
        put(fields,i*8,cover?q.cover:q,i>=pointCount&&a===b?q.order:-1,i<pointCount?0:split);
      }
      for(let i=0;i<N;i++){
        const item=nodes[i],n=item.node;
        item.box=cover?n.cover:n;
        put(fields,(Q+i)*8,item.box,n.order,item.next);
      }
      transfer(writer,input.subarray(0,size),true);
      transfer(reader,header,false);
      if(header.readUInt32LE()!==MAGIC||header.readUInt32LE(4)||header.readUInt32LE(8)!==device||header.readUInt32LE(12)!==Q)
        throw Error('Device or response identity differs');
      for(const offset of [16,24]){
        const t=header.readDoubleLE(offset);
        if(!Number.isFinite(t)||t<0)throw Error('Invalid accelerator duration');
      }
      transfer(reader,output.subarray(0,resultSize),false);
      const rows=new Uint32Array(output.buffer,output.byteOffset,Q*STRIDE);
      const hits=new Array(Q);
      // Validate ALL rows before issuing any mutating contact. The GPU only
      // produces suggestions. Exact live geometry determines admission.
      for(let i=0;i<Q;i++){
        const q=obj(i),box=cover?q.cover:q,root=i<pointCount?0:split,min=root&&a===b?q.order:-1;
        const pos=i*STRIDE,n=rows[pos];
        if(n>STRIDE)throw Error('Invalid overflow count');
        if(n===STRIDE){
          hits[i]=exact(nodes,root,box,min);stats.overflow++;continue;
        }
        const out=hits[i]=[];
        let prev=root-1;
        for(let j=1;j<=n;j++){
          const x=rows[pos+j];
          if(x<=prev||x>=nodes[root].next||nodes[x].node.left||nodes[x].node.order<=min)
            throw Error('Invalid ordered candidate');
          prev=x;
          if(overlaps(box,nodes[x].box))out.push(x);else stats.conservativeExtras++;
        }
        certifyGaps(nodes,root,box,min,out);
      }
      const ms=performance.now()-start;
      stats.calls++;stats.queries+=Q;stats.verifiedQueries+=Q;stats.boundaryMs+=ms;
      stats.kernelMs+=header.readDoubleLE(16);stats.nativeMs+=header.readDoubleLE(24);
      if(!rate||!force&&(rate.cpu||rate.n%32===0)){
        const refStart=performance.now();
        for(let i=0;i<Q;i++){
          const q=obj(i),root=i<pointCount?0:split;
          const expected=exact(nodes,root,cover?q.cover:q,root&&a===b?q.order:-1);
          if(expected.length!==hits[i].length||expected.some((v,j)=>v!==hits[i][j]))
            throw Error('CPU candidate order mismatch');
        }
        const cpuMs=performance.now()-refStart;
        rate={cpu:!force&&ms>=cpuMs,n:0,reference:cpuMs,deferred:0,
              retry:rate?.cpu?Math.min(512,rate.retry*4):4};
        policy.set(key,rate);
      }
      rate.n++;
      if(!force&&ms>rate.reference)rate.cpu=true;
      return {nodes,hits};
    }catch(e){
      disabled=true;stats.errors++;stats.failure=e.message;
      return null;
    }
  }
  return {scan,stats};
}

// Installed by the pinned numerical worker, never by remote input.
export async function variationalDevice(env=process.env){
 if(env.TEXTILE_GPU_PROTOCOL!=='variational-v2'||endianness()!=='LE')return null;
 const reader=Number(env.TEXTILE_GPU_READ_FD),writer=Number(env.TEXTILE_GPU_WRITE_FD);
 const device=devices.indexOf(env.TEXTILE_GPU_DEVICE);
 if(![0,1,2].includes(device)||device!==2&&env.TEXTILE_GPU_POLICY!=='benchmark'&&!(env.TEXTILE_GPU_POLICY==='qualified'&&(device===1||device===0&&env.TEXTILE_PHYSICAL_LOCAL==='1'&&/^[a-f0-9]{64}$/.test(env.TEXTILE_GPU_ASSET??'')))||
   ![reader,writer].every(n=>Number.isInteger(n)&&n>2)||reader===writer)return null;
 const {command,encodeVariationalShell,encodeSewnContactTree,intervalCommand,readDeviceReply,encodeDeviceCheckpoint,coupledTopology,coupledCheckpoint,coupledInterval,coupledSeamPacket,fineHistoryPacket}=await import('./web/textile_device_solver.js');
 const {contactOrderIdentity,exportContactOrder,deferredContactTopology,initializeDeferredContactOrder}=await import('./web/textile_contact.js');
 const {constraints}=await import('./web/textile_physics.js');
 const stats={protocol:env.TEXTILE_GPU_PROTOCOL,device:devices[device],precision:'binary64',
   uploads:0,attempts:0,deviceIntervals:0,portableIntervals:0,rollbacks:0,fallbacks:0,...(device===1?{metalShellIntervals:0,metalFullIntervals:0,metalDescents:0,partialDevice:'variational/legacy-shell+fine-history+links+self/capsule/skin/cross+rigid/occupancy/floor-contact'}:{}),
   faults:0,checkpointRebases:0,provisionalSubsteps:0,linkCount:0,callBytes:0,replyBytes:0,peakBufferBytes:0,kernelMs:0,boundaryMs:0,setupMs:0};
 let active=null,pending=null,disabled=false;
 const contexts=new Map();let selected=null,nextContext=1,frameMeshes=null;
 const skinRevisions=new WeakMap(),skinRefs=new Map();let nextSkinID=1;
 function dropSkin(piece){
   if(!piece?.skin)return;
   const id=piece.skin.geometryID,n=skinRefs.get(id)??0;if(n<=1)skinRefs.delete(id);else skinRefs.set(id,n-1);
   piece.skin=null;
 }
 function dropContext(scene){for(const piece of scene?.pieces??(scene?[scene]:[]))dropSkin(piece);}

 const sceneKey=meshes=>JSON.stringify(meshes.map(m=>m.id));
 function selectContext(meshes){
   const key=sceneKey(meshes);if(selected?.key===key)return;
   resolvePending();
   if(selected)selected.active=active;
   let slot=contexts.get(key);
   if(!slot){
     if(nextContext>=0xffffffff)throw Error('Device context identity exhausted');
     slot={id:nextContext++,key,active:null};contexts.set(key,slot);
   }
   selected=slot;active=slot.active;send(command(279,{n:slot.id}));
   stats.contextSwitches=(stats.contextSwitches??0)+1;
 }
 function beginFrame(meshes){frameMeshes=meshes;}
 function endFrame(report){
   if(!frameMeshes)return;
   const meshes=frameMeshes;frameMeshes=null;
   if(disabled)return;
   try{
     if(selected)selected.active=active;
     const retain=new Set(report?.components?.map(c=>JSON.stringify(c.ids))??[sceneKey(meshes)]);
     for(const [key,slot] of contexts)if(!retain.has(key)){
       if(selected===slot){resolvePending();send(command(279,{n:0}));selected=null;active=null;}
       dropContext(slot.active);send(command(280,{n:slot.id}));contexts.delete(key);
       stats.contextReleases=(stats.contextReleases??0)+1;
     }
     stats.residentContexts=contexts.size;
   }catch(e){disable(e);}
 }

 const timing=env.TEXTILE_GPU_PROFILE==='1'||env.TEXTILE_HOST_PROFILE==='1'||env.TEXTILE_NATIVE_HOST_PROFILE==='1';
 function send(data){
   const t=timing&&performance.now();transfer(writer,data,true);stats.callBytes+=data.length;
   if(timing)stats.writeMs=(stats.writeMs??0)+performance.now()-t;
 }
 function receive(length){
   const data=Buffer.allocUnsafe(length),t=timing&&performance.now();
   transfer(reader,data,false);stats.replyBytes+=length;
   if(timing){stats.readMs=(stats.readMs??0)+performance.now()-t;stats.readBuffers=(stats.readBuffers??0)+1;}
   return data;
 }
 // One-time native first-contact metadata exchange. A request is legal
 // only during the ordinary candidate reply, never during a sweep once
 // a persistent material order already exists.
 const ORDER_METADATA_MAGIC=0x314f5244;
 function physicalHeader(length){
   let first=receive(4);
   while(first.readUInt32LE(0)===ORDER_METADATA_MAGIC){
     const h=receive(12),index=h.readUInt32LE(0),nf=h.readUInt32LE(4),ne=h.readUInt32LE(8);
     const pieces=active?.pieces??(active?[active]:[]),piece=pieces[index];
     try{
       if(!piece||!(nf||ne)||nf!==(piece.pendingOrder?.triangles??0)||ne!==(piece.pendingOrder?.edges??0))throw Error('Unexpected first-contact metadata request');
       const raw=receive(48*(nf+ne)),bounds=(start,n)=>n?Array.from({length:n*6},(_,i)=>raw.readDoubleLE(48*start+8*i)):null;
       const order=initializeDeferredContactOrder(piece.shell.m,constraints,bounds(0,nf),bounds(nf,ne));
       if(nf&&order.triangles.length!==nf||ne&&order.edges.length!==ne)throw Error('Incomplete first-contact material permutation');
       const data=Buffer.alloc(4*(1+nf+ne));data.writeUInt32LE(ORDER_METADATA_MAGIC);
       if(nf)order.triangles.forEach((v,i)=>data.writeUInt32LE(v,4*(1+i)));
       if(ne)order.edges.forEach((v,i)=>data.writeUInt32LE(v,4*(1+nf+i)));
       send(data);piece.order=contactOrderIdentity(piece.shell.m);piece.pendingOrder=null;
       stats.nativeContactOrderInitializations=(stats.nativeContactOrderInitializations??0)+1;
     }catch(e){try{send(Buffer.alloc(4));}catch{}try{closeSync(reader);}catch{}try{closeSync(writer);}catch{}throw e;}
     first=receive(4);
   }
   return Buffer.concat([first,receive(length-4)]);
 }
 function orderFor(m){const existing=exportContactOrder(m);return existing??deferredContactTopology(m,constraints);}
 function pendingOrder(order){return order.triangles&&order.edges?null:{triangles:order.triangles?0:order.topology.faces.length,edges:order.edges?0:order.topology.edges.length};}
 function fallback(reason){stats.fallbacks++;const rows=stats.fallbackReasons??={};rows[reason]=(rows[reason]??0)+1;}
 function disable(e){disabled=true;active=pending=null;stats.faults++;stats.firstError??=e.message;stats.lastError=e.message;}
 function settle(commit){
   if(!pending)return;
   try{
     commit=!!commit&&!!active&&matchesPending(pending);
     send(command(commit?3:4));
     if(commit){
       active.last=pending;stats[device===2?'deviceIntervals':device===1?'metalShellIntervals':'portableIntervals']++;
       if(device===1&&pending.metalWhole){stats.metalFullIntervals++;if(env.TEXTILE_GPU_POLICY==='qualified')stats.deviceIntervals++;}

     }else stats.rollbacks++;
   }catch(e){disable(e);}
   pending=null;
 }
 function sameTopology(s,piece=active){
   return piece?.shell===s&&piece.order===contactOrderIdentity(s.m)&&
      piece.inv.length===s.inv.length&&!s.inv.some((v,i)=>!Object.is(v,piece.inv[i]));
 }
 function identical(s,last,piece=active,topologyChecked=false){
   if(!last||s.m.stepSeconds!==last.dt||!topologyChecked&&!sameTopology(s,piece))return false;
   for(let i=0;i<s.m.p.length;i++){
     const p=s.m.p[i],v=s.m.prev[i],j=3*i;
     if(!Object.is(p.x,last.p[j])||!Object.is(p.y,last.p[j+1])||!Object.is(p.z,last.p[j+2])||
        !Object.is(v.x,last.prev[j])||!Object.is(v.y,last.prev[j+1])||!Object.is(v.z,last.prev[j+2]))return false;
   }
   for(let i=0;i<s.tris.length;i++)for(let j=0;j<3;j++)
     if(!Object.is(s.tris[i].q[j],last.history[3*i+j]))return false;
   return true;
 }
 function matchesPending(last,topologyChecked=false){
   if(active?.pieces)return last?.articles?.length===active.pieces.length&&active.pieces.every((piece,i)=>identical(piece.shell,last.articles[i],piece,topologyChecked));
   return !!active?.shell&&identical(active.shell,last,active,topologyChecked);
 }
 function exactCurrent(piece){
   const s=piece.shell,m=s.m;
   return {dt:m.stepSeconds,p:Float64Array.from(m.p.flatMap(v=>v.toArray())),prev:Float64Array.from(m.prev.flatMap(v=>v.toArray())),history:Float64Array.from(s.tris.flatMap(t=>t.q))};
 }
 function currentState(){
   return active.pieces?{articles:active.pieces.map(exactCurrent)}:exactCurrent(active);
 }
 function restoreOuter(){
   if(!active?.checkpoints)return false;
   for(const [level,row] of active.checkpoints)if(matchesPending(row)){
     send(command(282,{n:level+1}));active.last=row;stats.deviceOuterRestores=(stats.deviceOuterRestores??0)+1;return true;
   }
   return false;
 }
 function saveOuter(level){
   if(!Number.isSafeInteger(level)||level<0||level>=0xfffffffe)return;
   const rows=active.checkpoints??=new Map();
   if(rows.has(level)&&matchesPending(rows.get(level)))return;
   send(command(283,{n:level+1}));const ok=receive(4).readUInt32LE(0);
   if(ok!==0&&ok!==1)throw Error('Invalid device outer checkpoint receipt');
   if(ok){rows.set(level,matchesPending(active.last)?active.last:currentState());stats.deviceOuterSaves=(stats.deviceOuterSaves??0)+1;}
   else{rows.delete(level);stats.deviceOuterMemoryFallbacks=(stats.deviceOuterMemoryFallbacks??0)+1;}
 }
 function resolvePending(){
   if(!pending)return;
   const keep=matchesPending(pending);send(command(keep?3:4));
   if(keep){active.last=pending;stats.provisionalSubsteps++;}
   else stats.rollbacks++;
   pending=null;
 }
 function prepareSkin(skin,piece){
   if(skin){
       const prior=piece.skin;
       let mode=0;
       // Newly interpolated body subintervals get their exact CPU BVH
       // ordering. Reuse the native chart if the actual permutation of
       // the same authored faces/edges matches, not just its dimensions.
       const sameOrder=(a,b)=>a.length===b.length&&a.every((v,i)=>v===b[i]);
       // A staged order token is issued only for a checked permutation.
       // Changed tokens still require the complete topology comparison.
       const sameTopology=prior&&(skin.identity&&prior.identity===skin.identity||prior.body.faces===skin.body.faces&&
         prior.body.p.length===skin.body.p.length&&
         sameOrder(prior.order.triangles,skin.order.triangles)&&sameOrder(prior.order.edges,skin.order.edges));
       if(sameTopology){
         mode=1;
         if(prior.body===skin.body&&skin.body.fixedSweptGeometry&&skin.revision&&prior.revision===skin.revision)mode=2;
       }
       const reusable=skin.body.fixedSweptGeometry&&skin.revision&&typeof skin.revision==='object';
       const shared=reusable?skinRevisions.get(skin.revision):null;
       let geometryID;
       if(mode===2)geometryID=prior.geometryID;
       else if(shared&&skinRefs.has(shared.geometryID)&&shared.body===skin.body&&shared.identity===skin.identity){
         geometryID=shared.geometryID;mode=3;
       }else{
         if(nextSkinID>=0xffffffff)throw Error('Skin sweep identities exhausted');
         geometryID=nextSkinID++;
       }
       if(prior?.geometryID!==geometryID){dropSkin(piece);skinRefs.set(geometryID,(skinRefs.get(geometryID)??0)+1);}
       skin={...skin,mode,geometryID};piece.skin=skin;
       if(reusable)skinRevisions.set(skin.revision,skin);
       stats.skinTopologyUploads=(stats.skinTopologyUploads??0)+ +(mode===0);
       stats.skinNumericUpdates=(stats.skinNumericUpdates??0)+ +(mode===1);
       stats.skinResidentReuses=(stats.skinResidentReuses??0)+ +(mode===2);
       stats.skinSharedReuses=(stats.skinSharedReuses??0)+ +(mode===3);
     }
   return skin;
 }
 const occupancyIDs=new WeakMap();let nextOccupancyID=1;
 function occupancyIdentity(grid){
   let id=occupancyIDs.get(grid.revision);
   if(!id){if(nextOccupancyID>=0xffffffff)throw Error("Occupancy identity exhausted");id=nextOccupancyID++;occupancyIDs.set(grid.revision,id);}
   return id;
 }
 function signatureBoxes(boxes){return boxes.map(b=>b.type==="occupancy"?{id:b.id,type:b.type,geometryID:occupancyIdentity(b.grid)}:b);}
 function prepareOccupancies(boxes,piece){
   const prior=piece.occupancies??[],ids=[];let index=0;
   const rows=boxes.map(b=>{
     if(b.type!=="occupancy")return b;
     const geometryID=occupancyIdentity(b.grid),mode=+(prior[index++]===geometryID);ids.push(geometryID);
     stats.occupancyUploads=(stats.occupancyUploads??0)+ +(mode===0);stats.occupancyReuses=(stats.occupancyReuses??0)+mode;
     return {...b,geometryID,mode};
   });
   piece.occupancies=ids;return rows;
 }
 function prepareFine(fine,piece,index){
   const prior=piece.fine;
   if(!fine||fine.base&&!prior){
     if(prior)send(fineHistoryPacket(index,null,0));piece.fine=null;return false;
   }
   const shell=constraints(fine.dense);
   let mode=1;
   if(prior?.shell===shell&&prior.identity===fine.identity){
     mode=prior.initial===fine.initial?2:3;
   }
   if(mode!==2&&fine.base){
     send(fineHistoryPacket(index,null,0));piece.fine=null;return false;
   }
   const token=mode===2?prior.next+1:1;
   if(!Number.isSafeInteger(token)||token>=0xffffffff)throw Error('Fine checkpoint identity exhausted');
   send(fineHistoryPacket(index,fine,mode,token,fine.base,fine.keep));
   piece.fine={identity:fine.identity,initial:fine.initial,next:token,dense:fine.dense,shell};
   stats.fineTrials=(stats.fineTrials??0)+1;stats.fineTopologyUploads=(stats.fineTopologyUploads??0)+ +(mode===1);
   return true;
 }
 function readFine(m,token){
   if(!token||disabled)return null;
   const rows=active?.pieces??(active?[active]:[]),index=rows.findIndex(x=>x.shell.m===m);
   if(index<0||!rows[index].fine)return null;
   try{
     send(command(278,{n:index,f:token}));
     const n=receive(4).readUInt32LE(0);
     if(!n)return null;
     if(n!==rows[index].fine.dense.faces.length*3)throw Error('Fine history receipt size changed');
     const data=receive(n*8),q=data.byteOffset%8===0?
       Array.from(new Float64Array(data.buffer,data.byteOffset,n)):Array.from({length:n},(_,i)=>data.readDoubleLE(i*8));
     if(!q.every(Number.isFinite))throw Error('Nonfinite fine history receipt');
     stats.fineReadbacks=(stats.fineReadbacks??0)+1;return q;
   }catch(e){disable(e);return null;}
 }
 function unsupportedReason(shells,links,dt){
   const unsupported=point=>point.samples?point.samples.some(row=>new Set(row.f).size!==3):point.f.length>4||new Set(point.f).size!==point.f.length;
   if(disabled)return 'device-fault';
   if(shells.some(s=>!s.simultaneous&&(s.projected||s.coupled)))return 'projected-shell';
   if(shells.some(s=>s.inv.some(x=>!x)))return 'fixed-material-DOF';
   if(links.some(({a,b})=>unsupported(a)||b&&unsupported(b)))return 'different-attachment-metric';
   if(links.some(({a,b,h})=>!b&&h.capacityN==null&&!h.slack&&a.w.includes(1)&&shells.some(s=>s.m===a.m&&s.bends.length&&dt*dt*(1+s.r.viscosity/dt)*s.bendingRateSquared>=1)))return 'implicit-stiff-grip-predictor';
   return null;
 }
 function readArticle(m,links,dt,passes,boxes,capsules,skin,countTime=true,track=false,fine=false){
   const n=m.p.length,f=m.faces.length;
     const header=physicalHeader(64),id=readDeviceReply(header,0,{state:false}).result;
     if(id.n!==n||id.f!==f||id.device!==device||id.accepted>passes||id.tries<id.accepted)
       throw Error('Invalid interval receipt');
     const groups=[...new Set(capsules.map(c=>c.id))],occupancies=boxes.filter(b=>b.type==="occupancy");
     const data=receive(24*(2*n+f)+8*(1+n+links.length+n*(boxes.length+occupancies.length)+(capsules.length||skin?3+n*groups.length:0)+(skin?3+n:0)+(track?6:0)+(fine?1:0)));
     const {result:r}=readDeviceReply(header,0,{payload:data});
     const extra=24*(2*n+f);
     const values=Array.from({length:1+n+links.length},(_,i)=>data.readDoubleLE(extra+i*8));
     if(!values.every(x=>x>=0&&Number.isFinite(x)))throw Error('Invalid contact receipt');
     for(let i=0;i<links.length;i++)if(values[i+1]>(links[i].h.capacityN??Infinity)*dt*dt)
       throw Error('Unphysical grip reaction');
     stats.peakBufferBytes=Math.max(stats.peakBufferBytes,values[0]);
     stats.linkCount+=links.length;if(countTime)stats.kernelMs+=r.deviceMs;if(device===1&&countTime)stats.metalDescents+=r.metalDescents??0;
     const boxForces=boxes.map(({id},j)=>{
       const force=new Float64Array(n);
       for(let i=0;i<n;i++){
         const value=data.readDoubleLE(extra+8*(values.length+j*n+i));
         if(!(value===-1||value>=0&&Number.isFinite(value)))throw Error('Invalid box reaction');
         force[i]=value;
       }
       return {id,force};
     });
     let occupancyIndex=0;
     for(const [j,b] of boxes.entries())if(b.type==="occupancy"){
       const at=extra+8*(values.length+n*boxes.length+n*occupancyIndex++),ranks=[];
       for(let i=0;i<n;i++){const rank=data.readDoubleLE(at+8*i);if(!Number.isSafeInteger(rank)||rank< -1||rank>=n*occupancies.length)throw Error("Invalid occupancy contact rank");if(rank>=0)ranks.push([i,rank]);}
       ranks.sort((a,b)=>a[1]-b[1]);boxForces[j].order=ranks.map(x=>x[0]);
     }
     let capsuleContact;
     if(capsules.length){
       let at=extra+8*(values.length+n*(boxes.length+occupancies.length));
       const take=()=>{const v=data.readDoubleLE(at);at+=8;return v;};
       const force=take(),work=take(),signedWork=take();
       if(![force,work,signedWork].every(Number.isFinite)||force<0||work<0)throw Error('Invalid capsule work receipt');
       const contacts=groups.map(id=>{
         const nodes=[];
         for(let i=0;i<n;i++){
           const rank=take();
           if(!Number.isSafeInteger(rank)||rank< -1||rank>=n*groups.length)throw Error('Invalid capsule touch order');
           if(rank>=0)nodes.push([i,rank]);
         }
         nodes.sort((a,b)=>a[1]-b[1]);return {id,nodes:nodes.map(r=>r[0])};
       });
       capsuleContact={force,work,signedWork,contacts};
     }
     let skinContact;
     if(skin){
       let at=extra+8*(values.length+n*(boxes.length+occupancies.length)+3+n*groups.length);
       const take=()=>{const v=data.readDoubleLE(at);at+=8;return v;};
       const force=take(),work=take(),signedWork=take(),nodes=[];
       if(![force,work,signedWork].every(Number.isFinite)||force<0||work<0)throw Error('Invalid signed skin work receipt');
       for(let i=0;i<n;i++){const rank=take();if(!Number.isSafeInteger(rank)||rank< -1||rank>=n)throw Error('Invalid skin touch order');if(rank>=0)nodes.push([i,rank]);}
       nodes.sort((a,b)=>a[1]-b[1]);skinContact={id:skin.body.id,force,work,signedWork,nodes:nodes.map(r=>r[0])};
     }
     let fineToken=0;
     if(fine){fineToken=data.readDoubleLE(data.length-(track?48:0)-8);if(!Number.isSafeInteger(fineToken)||fineToken<0||fineToken>=0xffffffff)throw Error('Invalid fine history checkpoint');}
     let sweptBounds;
     if(track){
       const at=data.length-48;const bounds=Array.from({length:6},(_,i)=>data.readDoubleLE(at+i*8));
       if(!bounds.every(Number.isFinite)||bounds.slice(0,3).some((x,i)=>x>bounds[i+3]))throw Error('Invalid observed component envelope');
       sweptBounds=bounds;
     }
     return {...r,dt,boxes:boxForces,capsuleContact,skinContact,sweptBounds,fineToken,lambdas:values.slice(1,1+links.length),floor:values.slice(1+links.length)};
 }
 function alignSingle(m,s,dt,start){
   const n=m.p.length,f=m.faces.length;
     selectContext([m]);resolvePending();
     if(!sameTopology(s)){
       const order=orderFor(m);
       const topology=encodeVariationalShell(m,m.stepSeconds??dt);
       const tree=encodeSewnContactTree(m,order,16*(n+order.topology.edges.length));
       if(active){dropContext(active);send(command(258));}
       send(topology);
       const hello=readDeviceReply(receive(64),0,{state:false}).result;
       if(hello.device!==device||hello.n!==n||hello.f!==f)throw Error('Unexpected solver identity');
       send(tree);active={shell:s,inv:Float64Array.from(s.inv),order:contactOrderIdentity(m),pendingOrder:pendingOrder(order)};stats.uploads++;stats.setupMs+=performance.now()-start;
     }else if(!identical(s,active.last,active,true)&&!restoreOuter()){
       send(encodeDeviceCheckpoint(m,m.stepSeconds??dt));stats.checkpointRebases++;active.last=currentState();
     }
   return true;
 }
 function solve(m,links,dt,passes,gravity,layered,boxes=[],capsules=[],skin=null,track=false,fine=null,level=null){
   const s=constraints(m);
   const reason=unsupportedReason([s],links,dt);if(reason){settle(false);fallback(reason);return null;}
   const start=performance.now(),n=m.p.length,f=m.faces.length;
   try{
     // The host transaction may have accepted a left child, retried it
     // from an ancestor, or discarded a candidate. Align the device to
     // its exact host state, never count a provisional child as an outer
     // accepted physical interval.
     if(!alignSingle(m,s,dt,start))return null;
     saveOuter(level);
     skin=prepareSkin(skin,active);boxes=prepareOccupancies(boxes,active);
     const hasFine=prepareFine(fine,active,0);
     const input=intervalCommand(m,links,dt,passes,gravity,layered,boxes,capsules,skin,null,track);
     stats.attempts++;
     send(input);
     pending=readArticle(m,links,dt,passes,boxes,capsules,skin,true,track,hasFine);return pending;
   }catch(e){disable(e);stats.fallbacks++;return null;}
   finally{stats.boundaryMs+=performance.now()-start;}
 }
 function solveOuter(m,links,dt,passes,gravity,layered,boxes,capsules,skin,depth,maxDepth,prefer,initialEnergy,fine=null,track=false,strictLocal=false){
   const s=constraints(m),reason=unsupportedReason([s],links,dt);
   if(reason)return null;
   const start=performance.now();
   try{
     if(!alignSingle(m,s,dt,start))return null;
     const signature=JSON.stringify([dt,passes,gravity,layered,depth,maxDepth,prefer,track,strictLocal,initialEnergy,signatureBoxes(boxes),capsules,links.map(({a,b,h,source})=>[a.f,a.w,a.samples,b?.f,b?.w,b?.samples,h.goal?.toArray(),h.slack,h.stiffnessNPerM,h.capacityN,source?.origin?.toArray(),source?.goal?.toArray()])]);
     if(!fine&&active.outerRejected?.signature===signature&&active.outerRejected.revision===skin?.revision&&matchesPending(active.outerRejected.state)){
       stats.nativeOuterReusedRejections=(stats.nativeOuterReusedRejections??0)+1;return active.outerRejected.numerical??null;
     }
     const revision=skin?.revision;
     skin=prepareSkin(skin,active);boxes=prepareOccupancies(boxes,active);const hasFine=prepareFine(fine,active,0);if(fine&&!hasFine)return null;
     send(command(286,{n:depth,f:maxDepth,h:+prefer,incidents:+strictLocal,materials:+!!(skin&&skin.body.p.some((v,i)=>!v.equals(skin.body.prev[i]))),dt,previousDt:initialEnergy}));
     send(intervalCommand(m,links,dt,passes,gravity,layered,boxes,capsules,skin,null,track));
     const driven=links.flatMap((link,i)=>link.source?[{i,source:link.source}]:[]);
     const targets=Buffer.alloc(4+56*driven.length);targets.writeUInt32LE(driven.length);
     for(const [j,{i,source}] of driven.entries()){
       const at=4+56*j;targets.writeUInt32LE(i,at);
       [...source.origin.toArray(),...source.goal.toArray()].forEach((v,k)=>targets.writeDoubleLE(v,at+8+8*k));
     }
     send(targets);
     const summary=physicalHeader(104),word=i=>summary.readUInt32LE(i*4),value=i=>summary.readDoubleLE(32+8*i);
     if(word(0)!==0x32534654||word(1)>(strictLocal?5:4))throw Error('Native outer receipt identity');
     const report={substeps:word(2),retries:word(3),iterationRetries:word(4),maxAcceptedSweeps:word(5),trials:word(6),sweeps:word(7),
       end:value(0),netWorkResidualJ:value(1),workToleranceJ:value(2),kernelMs:value(3),checked:true,unresolvedJ:summary.readDoubleLE(96),workBoundJ:value(4),handleWorkJ:value(6),capsuleWorkJ:value(5)};
     if(![report.end,report.netWorkResidualJ,report.workToleranceJ,report.kernelMs,report.workBoundJ,report.capsuleWorkJ,report.handleWorkJ,report.unresolvedJ].every(Number.isFinite))throw Error('Nonfinite native outer report');
     if(report.unresolvedJ<0)throw Error('Negative native local residual');
     if(device===1)stats.metalDescents+=summary.readUInt32LE(88);
     stats.nativeObservationCompactions=(stats.nativeObservationCompactions??0)+(summary.readUInt32LE(92)&0x7fffffff);
     stats.nativeOuterAttempts=(stats.nativeOuterAttempts??0)+1;stats.attempts+=report.trials;stats.kernelMs+=report.kernelMs;stats.nativeOuterSweeps=(stats.nativeOuterSweeps??0)+report.sweeps;
     active.checkpoints?.clear(); // native levels were independently used
     if(word(1)!==1){
       stats.lastOuterRejection={code:word(1),initialEnergyJ:initialEnergy,endJ:report.end,unresolvedJ:report.unresolvedJ,netJ:report.netWorkResidualJ,toleranceJ:report.workToleranceJ,substeps:report.substeps,trials:report.trials};
       active.last=currentState();stats.nativeOuterRejected=(stats.nativeOuterRejected??0)+1;stats.linkCount+=report.trials*links.length;
       if(word(1)===3)stats.nativeOuterOrderingFallbacks=(stats.nativeOuterOrderingFallbacks??0)+1;
       if(word(1)===4)stats.nativeOuterFineFallbacks=(stats.nativeOuterFineFallbacks??0)+1;
       // A checked numerical rejection owns an exact restored parent.
       // Do not lose that distinction and replay each substep on the host.
       // Code 5 is a failed strict leaf. Signed work covers only its completed prefix.
       if(word(1)===5)report.partial=true;
       const numerical=(word(1)===0||word(1)===5)&&report.trials?{numericalOuterRejected:true,report}:null;
       if(numerical||word(1)===3)active.outerRejected={signature,revision,state:active.last,numerical};
       return numerical;
     }
     active.outerRejected=null;
     if(!report.substeps)throw Error('Incomplete accepted native outer receipts');
     const finalDt=receive(8).readDoubleLE(0);if(!(finalDt>0&&finalDt<=dt))throw Error('Invalid final native substep');
     pending=readArticle(m,links,finalDt,passes*(strictLocal?8:4),boxes,capsules,skin,false,track,hasFine);pending.metalWhole=device===1&&pending.metalFullCandidate&&!!(summary.readUInt32LE(92)&0x80000000);stats.linkCount+=(report.trials-1)*links.length;
     const groups=[...new Set(capsules.map(c=>c.id))];
     let priorNodes={},priorContacts={},force=0,to=0;const intervals=[];
     for(let j=0;j<report.substeps;j++){
       const header=receive(28),from=header.readDoubleLE(0),end=header.readDoubleLE(8),currentForce=header.readDoubleLE(16),count=header.readUInt32LE(24);
       if(from!==to||!(end>from&&end<=1)||!Number.isFinite(currentForce)||currentForce<0||
         count>m.p.length*(boxes.length+groups.length+2))throw Error('Invalid accepted native outer observation');
       const data=receive(count*16),nodes={},contacts={};
       for(let k=0;k<count;k++){
         const type=data.readUInt32LE(k*16),group=data.readUInt32LE(k*16+4),node=data.readUInt32LE(k*16+8);
         const id=type===0||type===5?boxes[group]?.id:type===1?'floor':type===2?groups[group]:type===3?skin?.body.id:undefined;
         if(!id||node>=m.p.length)throw Error('Invalid native outer touch');
         contacts[id]=true;(nodes[id]??=new Set()).add(node);
       }
       Object.assign(contacts,priorContacts);
       for(const id of Object.keys(priorNodes)){const set=nodes[id]??=new Set();for(const i of priorNodes[id])set.add(i);}
       priorNodes=nodes;priorContacts=contacts;force=(force*from+currentForce*(end-from))/end;to=end;intervals.push({from,to:end,seconds:(end-from)*dt});
     }
     if(to!==1)throw Error('Incomplete accepted native outer time');
     stats.nativeOuterProposals=(stats.nativeOuterProposals??0)+1;
     return {candidate:pending,report,contacts:priorContacts,nodes:priorNodes,force,finalDt,intervals};
   }catch(e){disable(e);return null;}
   finally{stats.boundaryMs+=performance.now()-start;}
 }
 function alignCoupled(meshes,shells,dt,start){
   const count=meshes.length,n=meshes.reduce((v,m)=>v+m.p.length,0),f=meshes.reduce((v,m)=>v+m.faces.length,0);
     selectContext(meshes);resolvePending();
     if(active?.pieces?.length!==count||!shells.every((s,i)=>sameTopology(s,active.pieces[i]))){
       const orders=meshes.map(orderFor);
       if(active){dropContext(active);send(command(258));}
       send(coupledTopology(meshes,orders,dt));
       const hello=readDeviceReply(receive(64),0,{state:false}).result;
       if(hello.device!==device||hello.n!==n||hello.f!==f)throw Error('Unexpected coupled solver identity');
       active={pieces:shells.map((s,i)=>({shell:s,inv:Float64Array.from(s.inv),order:contactOrderIdentity(s.m),pendingOrder:pendingOrder(orders[i])}))};
       stats.uploads++;stats.setupMs+=performance.now()-start;
     }else if(!matchesPending(active.last,true)&&!restoreOuter()){
       send(coupledCheckpoint(meshes,dt));stats.checkpointRebases++;active.last=currentState();
     }
   return true;
 }
 function hostProfile(){
   if(env.TEXTILE_NATIVE_HOST_PROFILE!=='1'||disabled||device===1)return null;
   const stages=['startup','orchestration','input','setup','prepare','allocation','upload','download','copy','solve','output'];
   const counters=['allocatedBytes','allocationCount','peakLiveBytes','liveBytes','retainedReadbackBytes','ownershipSwapBytes','streamWaits'];
   send(command(290));const h=receive(16);
   if(device===0&&h.readUInt32LE(8)===23)stages.push(
     'outerInterval','trial','beginInterval','descend','lineSearch','attachments','refitContact',
     'solveContact','crossContact','external','solveSkin','finishInterval');
   // Earlier portable catalogs and device runtimes have only the seven
   // original counters. Subinterval skin LOD is a portable CPU extension.
   if(device===0&&[14,30].includes(h.readUInt32LE(12)))counters.push('skinLodEnabled','skinLodSweeps','skinLodInputs','skinLodLeaves','skinLodPartitions','skinLodPrepareNs','skinLodSolveNs');
   if(device===0&&h.readUInt32LE(12)===30)counters.push(
     'skinQueries','skinHits','skinVisits','skinPairs','skinReverse','skinEdges','skinContacts',
     'skinInitial','skinReused','skinWindings','skinIterations','skinRefitNs','skinSearchNs',
     'skinProjectNs','skinFallbacks','skinRebuilds');
   if(![0x31504854,1,stages.length,counters.length].every((v,i)=>h.readUInt32LE(i*4)===v))throw Error('Unexpected native host profile');
   const data=receive(32*stages.length),metrics=receive(8*counters.length);
   return {stages:Object.fromEntries(stages.map((stage,i)=>{
     const k=i*32;
     return [stage,{calls:Number(data.readBigUInt64LE(k)),bytes:Number(data.readBigUInt64LE(k+8)),inclusiveMs:data.readDoubleLE(k+16),exclusiveMs:data.readDoubleLE(k+24)}];
   })),...Object.fromEntries(counters.map((key,i)=>[key,Number(metrics.readBigUInt64LE(8*i))]))};
 }
 function profile(){
   const nativeHost=hostProfile();
   if(device!==2||env.TEXTILE_GPU_PROFILE!=='1')return timing?{stats:{...stats},nativeHost}:null;
   const names=['setup','prepare','upload','download','deviceCopy','predictAdmission','constitutiveDescent','bvhRefit','selfPairs','crossPairs','skinBVH','skinPairs','capsules','attachments','rigidFloor','fineHistory','historyVelocity','finalEnergy','outerWork','acceptedReadback','capsuleBroadPhase','capsuleSchedule','capsuleApply','capsuleReduction'];
   send(command(289));const h=receive(16);
   // The pinned 9105fe9 capsule baseline emits 24 phases.
   if(h.readUInt32LE(4)===32)names.push('skinBroadPhase','skinSchedule','skinApply','skinReduction','selfBroadPhase','selfProjection','crossBroadPhase','crossProjection');
   const counters=h.readUInt32LE(12);
   if(h.readUInt32LE(0)!==0x31505243||h.readUInt32LE(4)!==names.length||!(counters===10||(names.length===32&&(counters===24||counters===33||counters===34))))throw Error('Invalid CUDA profiling receipt');
   const rows=receive(names.length*28),sub=receive(counters*8),kernels=names.map((phase,i)=>({phase,calls:rows.readUInt32LE(28*i),bytes:Number(rows.readBigUInt64LE(28*i+4)),deviceMs:rows.readDoubleLE(28*i+12),hostInclusiveMs:rows.readDoubleLE(28*i+20)}));
   if(h.readUInt32LE(8)||kernels.some(x=>![x.deviceMs,x.hostInclusiveMs].every(v=>Number.isFinite(v)&&v>=0)))throw Error('CUDA timing measurement incomplete');
   const labels=['gradientGather','initialEnergyReduction','linePropose','lineFaceHinge','lineEnergyReduction'];
   const cycles=labels.map((phase,i)=>({phase,clockCycles:Number(sub.readBigUInt64LE(i*8))})),total=cycles.reduce((a,b)=>a+b.clockCycles,0);
   const contactSchedule=counters>=24?Object.fromEntries(['self','cross','skin'].map((family,j)=>[family,
     Object.fromEntries(['workspaceSweeps','candidateRows','windows','serialSweeps'].map((k,i)=>[k,Number(sub.readBigUInt64LE(80+32*j+i*8))]))])):undefined;
   if(contactSchedule)contactSchedule.orderedDecisions={start:Number(sub.readBigUInt64LE(176)),trial:Number(sub.readBigUInt64LE(184))};
   if(counters>=33)contactSchedule.selfReachability=Object.fromEntries(['reachableRows','provedNoEffectRows','executedNarrowRows','frontierWaves','maxFrontier','reachabilityCycles','graphCycles','applyCycles','receiptCycles'].map((k,i)=>[k,Number(sub.readBigUInt64LE(192+i*8))]));
   if(counters===34)contactSchedule.selfReachability.reachabilityWaves=Number(sub.readBigUInt64LE(264));
   return {nativeHost,contactSchedule,scope:'CUDA events; nested categories inclusive, no per-sweep synchronization',kernels,cooperativeDescent:cycles.map(v=>({...v,fraction:total?v.clockCycles/total:0})),capsuleSchedule:Object.fromEntries(['workspaceSweeps','candidateRows','maxLevels','overflowSweeps','serialSweeps'].map((k,i)=>[k,Number(sub.readBigUInt64LE(40+i*8))])),stats:{...stats}};
 }
 function solveCrossClock(meshes,left,dt){
   // The shared room/wardrobe correction owns no elapsed material time.
   // Device coordinates are provisional and accepted only by the
   // original caller's coupled writeback.
   const shells=meshes.map(constraints),start=performance.now(),count=meshes.length,n=meshes.reduce((v,m)=>v+m.p.length,0);
   if(disabled||left<=0||left>=count)return null;
   try{
     if(!alignCoupled(meshes,shells,dt,start))return null;
     send(command(288,{n:count,f:left,dt}));send(coupledSeamPacket(meshes,[]));
     const head=physicalHeader(64),word=i=>head.readUInt32LE(i*4),value=i=>head.readDoubleLE(32+i*8);
     if(word(0)!==0x31434354||word(1)!==device||word(2)!==count||word(3)!==n||word(7)<1||word(7)>6)throw Error('Invalid cross-clock numerical identity');
     const report={dt,vertexFace:word(4),edgeEdge:word(5),uncertain:word(6),passes:word(7),normalImpulseNs:value(0),maxCorrectionM:value(1),workBoundJ:value(2)};
     if(![report.normalImpulseNs,report.maxCorrectionM,report.workBoundJ].every(x=>Number.isFinite(x)&&x>=0))throw Error('Invalid cross-clock numerical receipt');
     const p=meshes.map(m=>{const data=receive(24*m.p.length),v=Float64Array.from({length:m.p.length*3},(_,i)=>data.readDoubleLE(i*8));if(!v.every(Number.isFinite))throw Error('Nonfinite cross-clock state');return v;});
     const data=receive(4*(n*count+count*count)),contacts=[];let offset=0;
     for(const [i,m] of meshes.entries()){
       const rows=[];
       for(const [j,other] of meshes.entries()){
         if((i<left)===(j<left))continue;
         const a=data.readUInt32LE(4*(n*count+i*count+j)),b=data.readUInt32LE(4*(n*count+j*count+i)),nodes=[];
         if(a>1||b>1)throw Error('Invalid cross-clock contact identity');
         for(let k=0;k<m.p.length;k++){const rank=data.readUInt32LE(4*(j*n+offset+k));if(rank!==0xffffffff){if(rank>=n*count)throw Error('Invalid cross-clock rank');nodes.push([k,rank]);}}
         if(a||b){nodes.sort((a,b)=>a[1]-b[1]);rows.push({id:other.id,nodes:nodes.map(row=>row[0])});}
       }
       contacts.push(rows);offset+=m.p.length;
     }
     // No native checkpoint is committed for this correction until the
     // actual caller's own transaction. Next numerical input aligns from
     // the accepted owner state, not these provisional coordinates.
     active.last=currentState();stats.nativeCrossClockCandidates=(stats.nativeCrossClockCandidates??0)+1;
     return {report,p,contacts};
   }catch(e){disable(e);return null;}
   finally{stats.boundaryMs+=performance.now()-start;}
 }
 function readCoupled(meshes,links,dt,passes,colliders,skins,track,hasFine,countTime){
   const count=meshes.length,n=meshes.reduce((v,m)=>v+m.p.length,0);
     const articles=meshes.map((m,i)=>readArticle(m,[],dt,passes,colliders[i].boxes,colliders[i].capsules,skins[i],countTime&&i===0,track,hasFine[i]));
     const data=receive(8*links.length+4*(n*count+count*count)),lambdas=links.map((link,i)=>{
       const v=data.readDoubleLE(i*8);if(!Number.isFinite(v)||v<0||v>(link.h.capacityN??Infinity)*dt*dt)throw Error('Invalid coupled grip reaction');return v;
     });
     let offset=0;
     for(const [i,m] of meshes.entries()){
       const contacts=[];
       for(let j=0;j<count;j++){
         if(i===j)continue;
         const nodes=[],a=data.readUInt32LE(8*links.length+4*(n*count+i*count+j)),b=data.readUInt32LE(8*links.length+4*(n*count+j*count+i));
         if(a>1||b>1)throw Error('Invalid coupled contact flag');
         for(let k=0;k<m.p.length;k++){
           const rank=data.readUInt32LE(8*links.length+4*(j*n+offset+k));
           if(rank===0xffffffff)continue;
           if(rank>=n*count)throw Error('Invalid coupled contact rank');
           nodes.push([k,rank]);
         }
         if(a||b){nodes.sort((a,b)=>a[1]-b[1]);contacts.push({id:meshes[j].id,nodes:nodes.map(row=>row[0])});}
       }
       articles[i].crossContacts=contacts;offset+=m.p.length;
     }
   return {articles,lambdas,dt};
 }
 function solveCoupledOuter(meshes,links,dt,passes,gravity,colliders,skins,depth,maxDepth,prefer,initialEnergy,fines=[],track=false,strictLocal=false){
   const shells=meshes.map(constraints),reason=unsupportedReason(shells,links,dt);
   if(reason)return null;
   const start=performance.now(),count=meshes.length;
   try{
     if(!alignCoupled(meshes,shells,dt,start))return null;
     const signature=JSON.stringify([dt,passes,gravity,depth,maxDepth,prefer,track,strictLocal,initialEnergy,colliders.map(c=>({...c,boxes:signatureBoxes(c.boxes)})),links.map(({a,b,h,source})=>[a.m.id,a.f,a.w,a.samples,b?.m?.id,b?.f,b?.w,b?.samples,h.goal?.toArray(),h.slack,h.stiffnessNPerM,h.capacityN,source?.origin?.toArray(),source?.goal?.toArray()])]);
     const revisions=skins.map(s=>s?.revision);
     if(!fines.some(Boolean)&&active.outerRejected?.signature===signature&&revisions.every((rev,i)=>rev===active.outerRejected.revisions?.[i])&&matchesPending(active.outerRejected.state)){
       stats.nativeOuterReusedRejections=(stats.nativeOuterReusedRejections??0)+1;return active.outerRejected.numerical??null;
     }
     skins=skins.map((skin,i)=>prepareSkin(skin,active.pieces[i]));colliders=colliders.map((c,i)=>({...c,boxes:prepareOccupancies(c.boxes,active.pieces[i])}));
     const hasFine=meshes.map((_,i)=>prepareFine(fines[i],active.pieces[i],i));if(fines.some((f,i)=>f&&!hasFine[i]))return null;
     send(command(287,{n:depth,f:maxDepth,h:+prefer,incidents:+strictLocal,dt,previousDt:initialEnergy}));
     send(coupledInterval(meshes,links,dt,passes,gravity,colliders,skins,track));
     const driven=links.flatMap((link,i)=>link.source?[{i,source:link.source}]:[]);
     const targets=Buffer.alloc(4+56*driven.length);targets.writeUInt32LE(driven.length);
     for(const [j,{i,source}] of driven.entries()){
       const at=4+56*j;targets.writeUInt32LE(i,at);
       [...source.origin.toArray(),...source.goal.toArray()].forEach((v,k)=>targets.writeDoubleLE(v,at+8+8*k));
     }
     send(targets);
     for(const [i,m] of meshes.entries()){
       const ids=links.flatMap(({h,b},j)=>!b&&h.id===m.id?[j]:[]),skin=skins[i];
       const rows=Buffer.alloc(8+4*ids.length);rows.writeUInt32LE(+!!(skin&&skin.body.p.some((v,k)=>!v.equals(skin.body.prev[k]))));rows.writeUInt32LE(ids.length,4);
       ids.forEach((j,k)=>rows.writeUInt32LE(j,8+4*k));send(rows);
     }
     const summary=physicalHeader(104),word=i=>summary.readUInt32LE(i*4),value=i=>summary.readDoubleLE(32+8*i);
     if(word(0)!==0x32534654||word(1)>(strictLocal?5:4))throw Error('Native coupled outer receipt identity');
     const report={substeps:word(2),retries:word(3),iterationRetries:word(4),maxAcceptedSweeps:word(5),trials:word(6),sweeps:word(7),
       end:value(0),netWorkResidualJ:value(1),workToleranceJ:value(2),kernelMs:value(3),checked:true,unresolvedJ:summary.readDoubleLE(96),workBoundJ:value(4),handleWorkJ:value(6),capsuleWorkJ:value(5)};
     if(![report.end,report.netWorkResidualJ,report.workToleranceJ,report.kernelMs,report.workBoundJ,report.capsuleWorkJ,report.handleWorkJ,report.unresolvedJ].every(Number.isFinite))throw Error('Nonfinite native coupled outer report');
     if(report.unresolvedJ<0)throw Error('Negative native local residual');
     if(device===1)stats.metalDescents+=summary.readUInt32LE(88);
     stats.nativeObservationCompactions=(stats.nativeObservationCompactions??0)+(summary.readUInt32LE(92)&0x7fffffff);
     stats.nativeOuterAttempts=(stats.nativeOuterAttempts??0)+1;stats.attempts+=report.trials;stats.kernelMs+=report.kernelMs;stats.nativeOuterSweeps=(stats.nativeOuterSweeps??0)+report.sweeps;
     stats.coupledAttempts=(stats.coupledAttempts??0)+report.trials;
     active.checkpoints?.clear();stats.linkCount+=report.trials*links.length;
     if(word(1)!==1){
       stats.lastOuterRejection={code:word(1),initialEnergyJ:initialEnergy,endJ:report.end,unresolvedJ:report.unresolvedJ,netJ:report.netWorkResidualJ,toleranceJ:report.workToleranceJ,substeps:report.substeps,trials:report.trials};
       active.last=currentState();stats.nativeOuterRejected=(stats.nativeOuterRejected??0)+1;
       if(word(1)===3)stats.nativeOuterOrderingFallbacks=(stats.nativeOuterOrderingFallbacks??0)+1;
       if(word(1)===4)stats.nativeOuterFineFallbacks=(stats.nativeOuterFineFallbacks??0)+1;
       // Code 5 is a failed strict leaf. Signed work covers only its completed prefix.
       if(word(1)===5)report.partial=true;
       const numerical=(word(1)===0||word(1)===5)&&report.trials?{numericalOuterRejected:true,report}:null;
       if(numerical||word(1)===3)active.outerRejected={signature,revisions,state:active.last,numerical};
       return numerical;
     }
     active.outerRejected=null;
     if(!report.substeps)throw Error('Incomplete accepted native coupled outer receipts');
     const finalDt=receive(8).readDoubleLE(0);if(!(finalDt>0&&finalDt<=dt))throw Error('Invalid coupled final native substep');
     pending=readCoupled(meshes,links,finalDt,passes*(strictLocal?8:4),colliders,skins,track,hasFine,false);pending.metalWhole=device===1&&pending.articles.every(r=>r.metalFullCandidate)&&!!(summary.readUInt32LE(92)&0x80000000);
     const observations=meshes.map(()=>({nodes:{},contacts:{},force:0,to:0}));const intervals=[];
     for(let j=0;j<report.substeps;j++)for(const [i,m] of meshes.entries()){
       const prior=observations[i],{boxes,capsules}=colliders[i],groups=[...new Set(capsules.map(c=>c.id))],skin=skins[i];
       const header=receive(28),from=header.readDoubleLE(0),end=header.readDoubleLE(8),force=header.readDoubleLE(16),hits=header.readUInt32LE(24);
       if(from!==prior.to||!(end>from&&end<=1)||!Number.isFinite(force)||force<0||hits>m.p.length*(boxes.length+groups.length+count+2)+count)throw Error('Invalid native coupled outer observation');
       const data=receive(hits*16),nodes={},contacts={};
       for(let k=0;k<hits;k++){
         const type=data.readUInt32LE(k*16),group=data.readUInt32LE(k*16+4),node=data.readUInt32LE(k*16+8);
         const id=type===0||type===5?boxes[group]?.id:type===1?'floor':type===2?groups[group]:type===3?skin?.body.id:type===4&&group!==i?meshes[group]?.id:undefined;
         if(!id||node>=m.p.length&&!(type===4&&node===0xffffffff))throw Error('Invalid coupled native touch');
         contacts[id]=true;if(node!==0xffffffff)(nodes[id]??=new Set()).add(node);
       }
       Object.assign(contacts,prior.contacts);
       for(const id of Object.keys(prior.nodes)){const set=nodes[id]??=new Set();for(const k of prior.nodes[id])set.add(k);}
       observations[i]={nodes,contacts,force:(prior.force*from+force*(end-from))/end,to:end};
       if(i===0)intervals.push({from,to:end,seconds:(end-from)*dt});
     }
     if(observations.some(r=>r.to!==1))throw Error('Incomplete accepted native coupled outer time');
     stats.nativeOuterProposals=(stats.nativeOuterProposals??0)+1;stats.coupledOuterProposals=(stats.coupledOuterProposals??0)+1;
     return {candidate:pending,report,observations,finalDt,intervals};
   }catch(e){disable(e);return null;}
   finally{stats.boundaryMs+=performance.now()-start;}
 }
 function solveCoupled(meshes,links,dt,passes,gravity,colliders,skins,track=false,fines=[],level=null){
   const shells=meshes.map(constraints);
   const reason=unsupportedReason(shells,links,dt);if(reason){settle(false);fallback(reason);return null;}
   const start=performance.now(),n=meshes.reduce((v,m)=>v+m.p.length,0),f=meshes.reduce((v,m)=>v+m.faces.length,0);
   const count=meshes.length;
   try{
     if(!alignCoupled(meshes,shells,dt,start))return null;
     saveOuter(level);
     skins=skins.map((skin,i)=>prepareSkin(skin,active.pieces[i]));colliders=colliders.map((c,i)=>({...c,boxes:prepareOccupancies(c.boxes,active.pieces[i])}));
     const hasFine=meshes.map((_,i)=>prepareFine(fines[i],active.pieces[i],i));
     send(coupledInterval(meshes,links,dt,passes,gravity,colliders,skins,track));stats.attempts++;
     const candidate=readCoupled(meshes,links,dt,passes,colliders,skins,track,hasFine,true);
     stats.coupledAttempts=(stats.coupledAttempts??0)+1;stats.linkCount+=links.length;
     pending=candidate;return pending;
   }catch(e){disable(e);stats.fallbacks++;return null;}
   finally{stats.boundaryMs+=performance.now()-start;}
 }
 return {solve,solveOuter,solveCoupledOuter,solveCoupled,solveCrossClock,profile,settle,fallback,readFine,beginFrame,endFrame,stats};
}
