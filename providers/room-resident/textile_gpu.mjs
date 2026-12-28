// The supervisor passes only blocking descriptors connected to the pinned
// device process. The numerical worker never executes a path from a request.
import {readSync,writeSync} from 'node:fs';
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
