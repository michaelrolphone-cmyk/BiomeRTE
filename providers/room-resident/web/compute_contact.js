// Exact occupancy for the native garment barrier. Compact bitsets cross the
// WebGPU boundary, never cloth positions or a previous frame's distance field.
// JS uses double precision between Float32 stores. Triangles whose rounding is
// ambiguous in f32 are retried on the CPU, in this same solve.
const kernel=`
struct Size { nx:u32, ny:u32, count:u32, offset:u32 }
@group(0) @binding(0) var<uniform> dims:Size;
@group(0) @binding(1) var<storage,read> vertices:array<f32>;
@group(0) @binding(2) var<storage,read> indices:array<u32>;
@group(0) @binding(3) var<storage,read_write> bits:array<atomic<u32>>;
fn point(i:u32) -> vec3f {
  let p=3u*indices[i];
  return vec3f(vertices[p],vertices[p+1u],vertices[p+2u]);
}
fn retry(id:u32){
  atomicOr(&bits[dims.offset+(id>>5u)],1u<<(id&31u));
}
@compute @workgroup_size(64)
fn raster(@builtin(global_invocation_id) index:vec3u){
  let id=index.x;
  if(id>=dims.count){return;}
  let a=point(3u*id);
  let u=point(3u*id+1u)-a;
  let v=point(3u*id+2u)-a;
  let span=max(max(abs(u),abs(v)),abs(u-v));
  let edge=max(max(span.x,span.y),span.z);
  let extent=edge*1.45;
  // All coordinates are positive Float32 samples below 1024. Budget for
  // subtracts, two products/divisions, additions and half-cell rounding
  // at this triangle's magnitude. Use the CPU at a step or cell boundary.
  let guard=max(1.0,max(max(a.x,a.y),a.z)+2.0*edge)*0.0000015;
  if(extent>96.0 || abs(extent-round(extent))<guard){
    retry(id);return;
  }
  let steps=u32(ceil(extent));
  // All vertices are marked separately, including unindexed vertices.
  if(steps<=1u){return;}
  for(var j=0u;j<steps;j++){
    let start=select(0u,1u,j==0u);
    for(var k=start;k<=steps-j;k++){
      let p=a+u*(f32(j)/f32(steps))+v*(f32(k)/f32(steps));
      if(any(abs(fract(p)-vec3f(0.5))<vec3f(guard))){
        // Earlier, unambiguous bits remain correct. OR is idempotent.
        retry(id);return;
      }
      let b=vec3u(p+vec3f(0.5));
      let voxel=b.x+dims.nx*(b.y+dims.ny*b.z);
      atomicOr(&bits[voxel>>5u],1u<<(voxel&31u));
    }
  }
}`;

const stats={backend:'cpu',dispatches:0,fallbacks:0,cacheHits:0,triangles:0,cpuRetries:0,lastMs:0,reason:''};
function report(){globalThis.__roomComputeStats=stats}
export function cachedContact(){stats.cacheHits++;report()}

// JS oracle shared by synchronous callers, device fallback, and uncertain GPU
// triangles. The order of operations matches the original barycentric samples.
function triangle(xyz,ix,index,mark){
  const i=3*index;
  const a=3*ix[i],b=3*ix[i+1],c=3*ix[i+2];
  const x=xyz[a],y=xyz[a+1],z=xyz[a+2];
  const u=xyz[b]-x,v=xyz[b+1]-y,w=xyz[b+2]-z;
  const l=xyz[c]-x,m=xyz[c+1]-y,n=xyz[c+2]-z;
  const steps=Math.ceil(Math.max(Math.abs(u),Math.abs(v),Math.abs(w),Math.abs(l),Math.abs(m),Math.abs(n),Math.abs(u-l),Math.abs(v-m),Math.abs(w-n))*1.45);
  for(let j=0;j<steps;j++)for(let k=j?0:1;k<=steps-j;k++){
    const r=j/steps,t=k/steps;
    mark(x+r*u+t*l,y+r*v+t*m,z+r*w+t*n);
  }
}
export function rasterCPU(xyz,ix,mark){
  for(let i=0;i<ix.length/3;i++)triangle(xyz,ix,i,mark);
}

function withDeadline(promise,ms){
  let timer;
  return Promise.race([promise,new Promise((_,reject)=>{
    timer=setTimeout(()=>reject(new Error('contact GPU timeout')),ms);
  })]).finally(()=>clearTimeout(timer));
}

let ready;
async function initialize(){
  const adapter=await globalThis.navigator?.gpu?.requestAdapter();
  if(!adapter)throw new Error('no WebGPU adapter');
  const device=await adapter.requestDevice();
  try{
    const module=device.createShaderModule({label:'Skin occupancy',code:kernel});
    const pipeline=await device.createComputePipelineAsync({
      layout:'auto',compute:{module,entryPoint:'raster'}
    });
    device.lost.then(()=>{
      if(stats.backend==='webgpu'){stats.backend='cpu';stats.reason='device lost'}
    });
    return {device,pipeline};
  }catch(e){device.destroy();throw e}
}

// One rasterizer per immutable topology. Buffers grow only if the posed
// bounds exceed the previous capacity, and are reused for subsequent poses.
export function contactRasterizer(){
  let gpu,engine,disabled=false,checked=false;
  function dispose(){
    if(gpu)for(const b of gpu.buffers)b.destroy();
    gpu=null;
  }
  return async function raster(xyz,ix,nx,ny,nz,mark,markVoxel){
    report();
    if(disabled||!ix.length||Math.max(nx,ny,nz)>1024){
      stats.backend='cpu';stats.fallbacks++;rasterCPU(xyz,ix,mark);return;
    }
    const start=performance.now();
    try{
      ready??=initialize();
      engine??=await withDeadline(ready,2000);
      const {device,pipeline}=engine;
      const count=ix.length/3,offset=Math.ceil(nx*ny*nz/32);
      const length=(offset+Math.ceil(count/32))*4;
      if(!gpu||gpu.length<length||gpu.ix!==ix||gpu.vertices.size!==xyz.byteLength){
        dispose();
        const buffers=[];
        const buffer=(size,usage)=>{
          const b=device.createBuffer({size,usage});
          buffers.push(b);return b;
        };
        device.pushErrorScope('validation');
        let group;
        try{
          const {UNIFORM,STORAGE,COPY_SRC,COPY_DST,MAP_READ}=GPUBufferUsage;
          const capacity=4*Math.ceil(length*1.25/4);
          const params=buffer(16,UNIFORM|COPY_DST);
          const vertices=buffer(xyz.byteLength,STORAGE|COPY_DST);
          const indices=buffer(ix.byteLength,STORAGE|COPY_DST);
          const out=buffer(capacity,STORAGE|COPY_SRC|COPY_DST);
          const read=buffer(capacity,MAP_READ|COPY_DST);
          group=device.createBindGroup({layout:pipeline.getBindGroupLayout(0),
            entries:[params,vertices,indices,out].map((buffer,binding)=>({binding,resource:{buffer}}))});
          device.queue.writeBuffer(indices,0,ix);
          gpu={params,vertices,out,read,group,length:capacity,buffers,ix};
        }finally{
          const err=await device.popErrorScope();
          if(err)throw err;
        }
      }
      const {params,vertices,out,read,group}=gpu;
      device.pushErrorScope('validation');
      let check;
      try{
        device.queue.writeBuffer(params,0,new Uint32Array([nx,ny,count,offset]));
        device.queue.writeBuffer(vertices,0,xyz);
        const cmd=device.createCommandEncoder();
        cmd.clearBuffer(out,0,length);
        const pass=cmd.beginComputePass();
        pass.setPipeline(pipeline);pass.setBindGroup(0,group);
        pass.dispatchWorkgroups(Math.ceil(count/64));pass.end();
        cmd.copyBufferToBuffer(out,0,read,0,length);
        device.queue.submit([cmd.finish()]);
      }finally{check=device.popErrorScope()}
      const [err]=await withDeadline(Promise.all([check,read.mapAsync(GPUMapMode.READ,0,length)]),500);
      if(err)throw err;
      let retries=0;
      try{
        const words=new Uint32Array(read.getMappedRange(0,length));
        // Check the first real mesh on this adapter before committing any
        // GPU results. A driver precision discrepancy disables the shortcut
        // and the catch path recomputes the same step at full resolution.
        if(!checked){
          const actual=words.slice(0,offset),expected=new Uint32Array(offset);
          const fill=target=>(x,y,z)=>{
            const voxel=(x+.5|0)+nx*((y+.5|0)+ny*(z+.5|0));
            target[voxel>>>5]|=1<<(voxel&31);
          };
          const retry=fill(actual),reference=fill(expected);
          // The CPU raster includes a corner when steps==1. The GPU
          // intentionally skips it because every vertex is already marked
          // by the common vertex pass. Compare the complete occupancy.
          for(let i=0;i<xyz.length;i+=3){
            retry(xyz[i],xyz[i+1],xyz[i+2]);
            reference(xyz[i],xyz[i+1],xyz[i+2]);
          }
          for(let i=0;i<count;i++)if(words[offset+(i>>>5)]&(1<<(i&31)))triangle(xyz,ix,i,retry);
          rasterCPU(xyz,ix,reference);
          let diff=0;
          for(let i=0;i<offset;i++)if(expected[i]!==actual[i])diff++;
          if(diff)throw Error('Device skin grid differs from CPU in '+diff+' words');
          checked=true;stats.referenceVerified=true;
        }
        for(let w=0;w<words.length;w++){
          let bits=words[w];
          while(bits){
            const bit=31-Math.clz32(bits&-bits);
            if(w<offset)markVoxel(w*32+bit);
            else{triangle(xyz,ix,(w-offset)*32+bit,mark);retries++}
            bits&=bits-1;
          }
        }
      }finally{read.unmap()}
      stats.backend='webgpu';stats.dispatches++;stats.triangles=count;stats.cpuRetries=retries;
      stats.lastMs=performance.now()-start;stats.reason='';
    }catch(e){
      dispose();disabled=true;stats.backend='cpu';stats.fallbacks++;
      stats.reason=e?.name==='Error'?e.message.slice(0,120):e?.name||'unavailable';
      rasterCPU(xyz,ix,mark);
    }
  };
}
