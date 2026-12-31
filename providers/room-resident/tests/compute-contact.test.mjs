import assert from 'node:assert/strict';
import {test} from 'node:test';
import {createRequire} from 'node:module';
import {readFile} from 'node:fs/promises';
import * as T from 'three';
import {garmentBarrier} from '../web/garments.js';
import {contactRasterizer,rasterCPU} from '../web/compute_contact.js';

function setup(){
  const box=new T.BoxGeometry(.09,.09,.09,10,10,10);
  const surface={o:new T.Mesh(box),k:'Surface'};
  const n=box.attributes.position.count,B=new Float32Array(n*12);
  const geometry=new T.PlaneGeometry(.04,.04,10,10),p=geometry.attributes.position;
  const item={o:new T.Mesh(geometry),cloth:true,freeWorld:new Float32Array(p.array.length)};
  const barrier=garmentBarrier({fabric:{base:[[surface,n]],B},list:[item,surface],contact15:{}});
  return {box,barrier,async run(z,height,compute){
    barrier.restore();
    for(let i=0;i<n;i++)for(let j=0;j<3;j++)
      B[i*12+j]=(box.attributes.position.array[3*i+j]+(j===2?z:0))/.0024;
    for(let i=0;i<p.count;i++)p.setZ(i,height);
    for(let i=0;i<p.array.length;i++)item.freeWorld[i]=p.array[i]/.0024;
    if(compute)await barrier.prepareAsync();
    barrier(new Map(),true);
    return {
      positions:p.array.slice(),native:item.freeWorld.slice(),
      triangles:geometry.index.array.slice(0,geometry.index.count),
      normals:geometry.attributes.normal.array.slice()
    };
  }};
}

test('identical skin reuses its exact field but cloth, pose and topology still advance',async()=>{
  const a=setup(),b=setup();
  const compare=async(z,h)=>{
    const result=await a.run(z,h,true);
    assert.deepEqual(result,await b.run(z,h,false));
    return result;
  };
  const first=await compare(0,.037);
  const stats=globalThis.__roomComputeStats;
  const hits=stats.cacheHits;
  const next=await compare(0,.08);
  assert.ok(stats.cacheHits>hits);
  assert.notDeepEqual(first.positions,next.positions);
  const warmHits=stats.cacheHits;
  const moved=await compare(.012,.048);
  assert.equal(stats.cacheHits,warmHits);
  assert.notDeepEqual(first.positions,moved.positions);
  for(const {box} of [a,b])box.index.array.reverse();
  await compare(.012,.050);
  assert.equal(stats.cacheHits,warmHits);
});

// Run identically in Node (no GPU) and a secure local browser with WebGPU.
async function parity(make,reference){
  const run=make(),nx=120,ny=220,nz=73;
  let seed=87234;
  const rand=()=>((seed=Math.imul(seed,1664525)+1013904223|0)>>>0)/4294967296;
  const xyz=new Float32Array(9*4096),ix=Uint32Array.from({length:xyz.length/3},(_,i)=>i);
  let mismatch=0,occupied=0;
  for(let f=0;f<5;f++){
    for(let i=0;i<xyz.length;i+=9)for(let j=0;j<3;j++){
      xyz[i+j]=14+rand()*([nx,ny,nz][j]-28);
      xyz[i+j+3]=xyz[i+j]+14*rand()-7;
      xyz[i+j+6]=xyz[i+j]+14*rand()-7;
    }
    // Half-cell and zero-area cases. Reuse the same buffers and change pose.
    xyz.set([6.5,4,5, 8.5,4,5, 6.5,6,5, 11,12,13, 11,12,13, 11,12,13]);
    // Tiny triangles only mark corners in the CPU reference. Their
    // vertices already exist in the common pass on both paths.
    xyz.set([1,1,1, 1.625,1,1, 1,1.625,1],18);
    const want=new Uint8Array(nx*ny*nz),got=new Uint8Array(want.length);
    const mark=a=>(x,y,z)=>{a[(x+.5|0)+nx*((y+.5|0)+ny*(z+.5|0))]=1};
    const oracle=mark(want),candidate=mark(got);
    for(let i=0;i<xyz.length;i+=3){
      oracle(xyz[i],xyz[i+1],xyz[i+2]);candidate(xyz[i],xyz[i+1],xyz[i+2]);
    }
    reference(xyz,ix,oracle);
    await run(xyz,ix,nx,ny,nz,candidate,i=>{got[i]=1});
    for(let i=0;i<want.length;i++){
      if(want[i]!==got[i])mismatch++;
      occupied+=got[i];
    }
  }
  return {mismatch,occupied,...globalThis.__roomComputeStats};
}

test('adapter fallback evaluates every triangle in the same tick',async()=>{
  const r=await parity(contactRasterizer,rasterCPU);
  assert.equal(r.mismatch,0);
  assert.ok(r.occupied>100000);
  if(!globalThis.navigator?.gpu)assert.ok(r.fallbacks>=5);
});

// Set ROOM_COMPUTE_BROWSER to a Chrome executable. No production site,
// pairing information or model files are used by this optional device test.
test('WebGPU skin occupancy matches CPU, even at half-cell boundaries',
  {skip:!process.env.ROOM_COMPUTE_BROWSER},async t=>{
    const {chromium}=createRequire(import.meta.url)('playwright');
    const browser=await chromium.launch({
      executablePath:process.env.ROOM_COMPUTE_BROWSER,
      args:process.env.ROOM_COMPUTE_SOFTWARE?['--enable-unsafe-webgpu','--enable-unsafe-swiftshader','--use-angle=swiftshader']:[]
    });
    try{
      const page=await browser.newPage();
      const src=await readFile(new URL('../web/compute_contact.js',import.meta.url),'utf8');
      await page.route('http://127.0.0.1/**',route=>{
        const script=route.request().url().endsWith('/raster.js');
        return route.fulfill({contentType:script?'text/javascript':'text/html',body:script?src:'<!doctype html>'});
      });
      await page.goto('http://127.0.0.1/');
      const r=await page.evaluate(`import('/raster.js').then(m=>(${parity.toString()})(m.contactRasterizer,m.rasterCPU))`);
      t.diagnostic(JSON.stringify(r));
      assert.equal(r.backend,'webgpu');assert.equal(r.dispatches,5);
      assert.equal(r.referenceVerified,true);
      assert.equal(r.fallbacks,0);assert.ok(r.cpuRetries>0&&r.cpuRetries<r.triangles);
      assert.equal(r.mismatch,0);
      assert.ok(r.occupied>100000);
    }finally{await browser.close()}
  });
