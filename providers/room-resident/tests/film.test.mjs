import {test} from 'node:test';
import assert from 'node:assert/strict';
import {webcrypto} from 'node:crypto';
import * as T from 'three';
import {bakeVertices,createStudio,geometryChanged} from '../web/film.js';

// No WebGL or display is needed for scene extraction. This stub omits only
// Canvas2D painting and PNG compression, tested separately in Chromium.
function canvases(t) {
  const context=new Proxy({}, {get:()=>()=>({addColorStop(){}})});
  const previous=globalThis.document;
  globalThis.document={createElement:()=>({
    getContext:()=>context,
    toBlob:done=>done(new Blob(['png fixture']))
  })};
  t.after(()=>{globalThis.document=previous});
}

function shot(){
  return {state:{x:.24,z:.32,yaw:.1,phoneHeld:true,posture:'standing',clock:23.4,
    outfit:'rose',hour:14,lamp:true,room:{daylight:0,ceiling:35,ceilingColor:'#ff0000'}},
    frames:2,fps:24,lens:'front'};
}

async function unpack(blob){
  const data=Buffer.from(await blob.arrayBuffer());
  const start=4+data.readUInt32LE(0);
  const meta=JSON.parse(data.toString('utf8',4,start));
  const spans=[];
  for(const m of meta.meshes){
    assert.ok(m.matrix.length===16 && m.matrix.every(Number.isFinite));
    for(const key of ['position','normal','index','color','uv'])if(m[key])spans.push(m[key]);
    if(!m.position)continue;
    const count=m.position[1]/12;
    assert.ok(count>0 && Number.isInteger(count));
    assert.equal(m.normal[1],count*12);
    if(m.uv)assert.equal(m.uv[1],count*8);
    if(m.color)assert.equal(m.color[1],count*12);
    if(m.index){
      assert.equal(m.index[1]%12,0);
      for(let i=0;i<m.index[1];i+=4)assert.ok(data.readUInt32LE(start+m.index[0]+i)<count);
    }else assert.equal(count%3,0);
  }
  for(const texture of meta.textures){
    spans.push(texture.data);
    assert.equal(data.toString('ascii',start+texture.data[0],start+texture.data[0]+texture.data[1]),'png fixture');
  }
  let offset=start;
  for(const [pos,len] of spans.sort((a,b)=>a[0]-b[0])){
    assert.equal(pos+start,offset);
    offset+=len;
  }
  assert.equal(offset,data.length);
  return meta;
}

test('a frozen camera take retains real geometry, materials, mirrors and lighting across frames',async t=>{
  canvases(t);
  const job=shot();
  const studio=await createStudio(job,()=>assert.fail('Do not fetch a phone screen'));
  job.state.room.ceiling=0;
  job.state.clock+=45;
  await assert.rejects(studio.frame(1),/sequential/);
  const first=await unpack(await studio.frame(0));
  assert.equal(first.index,0);
  assert.equal(first.meshes.filter(m=>m.material.mirror).length,2);
  assert.ok(first.meshes.some(m=>m.name.startsWith('Bedroom/Architecture')&&m.color));
  assert.ok(first.meshes.some(m=>m.material.transparent && m.material.opacity===.19));
  assert.ok(first.meshes.some(m=>m.material.character));
  assert.ok(!first.meshes.some(m=>m.name.includes('Android display')));
  assert.ok(first.meshes.filter(m=>m.name.includes('Android handset')).every(m=>!m.material.character));
  assert.ok(first.textures.length>0);
  for(const m of first.meshes)if(m.material.map!==null)assert.ok(first.textures[m.material.map]);
  assert.equal(first.lights.find(l=>l.name==='window').intensity,0);
  const ceiling=first.lights.find(l=>l.name==='ceiling');
  assert.equal(ceiling.intensity,2.7);
  assert.deepEqual(ceiling.color,[1,0,0]);
  const second=await unpack(await studio.frame(1));
  assert.equal(second.index,1);
  assert.notDeepEqual(first.camera.matrix,second.camera.matrix);
  assert.ok(second.meshes.length>0 && second.meshes.length<first.meshes.length);
  assert.equal(second.textures.length,0);
  for(const m of second.meshes){
    assert.equal(m.name,first.meshes[m.id].name);
    assert.equal(m.material,undefined);
    assert.equal(m.position,undefined); // the built-in rig is rigid
  }
  await assert.rejects(studio.frame(2),/sequential/);
});

test('a fixed transform still exports cloth deformation and revised shading normals',()=>{
  const mesh=new T.Mesh(new T.PlaneGeometry()),part={mesh};
  const g=mesh.geometry;
  assert.ok(geometryChanged(part));
  assert.ok(!geometryChanged(part));
  g.attributes.position.setZ(1,.02);
  g.attributes.position.needsUpdate=true;
  assert.ok(geometryChanged(part));
  g.attributes.normal.needsUpdate=true;
  assert.ok(geometryChanged(part));
  g.setAttribute('normal',g.attributes.normal.clone());
  assert.ok(geometryChanged(part));
  const buffer=new T.InterleavedBuffer(new Float32Array(24),6);
  g.setAttribute('normal',new T.InterleavedBufferAttribute(buffer,3,3));
  assert.ok(geometryChanged(part));
  assert.ok(!geometryChanged(part));
  buffer.needsUpdate=true;
  assert.ok(geometryChanged(part));
  // A solver may write without bumping the version outside WebGL.
  part.system='Top';
  g.attributes.position.array[2]=.03;
  assert.ok(geometryChanged(part));
  assert.ok(geometryChanged(part));
});

test('unavailable private cast never silently becomes the stand-in',async t=>{
  canvases(t);
  globalThis.crypto??=webcrypto;
  const job=shot();
  job.state.portrait=true;
  job.models=['rose'];
  await assert.rejects(createStudio(job,()=>assert.fail('Do not load a different release')),/Missing captured/);
  job.portraitDigest='0'.repeat(64);
  await assert.rejects(createStudio(job,path=>{
    assert.equal(path,'/model/portrait.gz');
    return new ArrayBuffer(64);
  }),/differs/);
});

test('bind-space extraction matches Three skinning with morphs and a transformed root',()=>{
  const geo=new T.BufferGeometry();
  geo.setAttribute('position',new T.Float32BufferAttribute([.1,.2,.3, .3,.2,.1, .1,.4,.2],3));
  geo.setAttribute('normal',new T.Float32BufferAttribute([1,0,0, 0,1,0, 0,0,1],3));
  geo.setAttribute('skinIndex',new T.Uint16BufferAttribute([0,1,0,0, 1,0,0,0, 0,1,0,0],4));
  geo.setAttribute('skinWeight',new T.Uint8BufferAttribute([125,130,0,0, 255,0,0,0, 200,55,0,0],4,true));
  geo.morphAttributes.position=[new T.Float32BufferAttribute([0,.06,0, 0,.1,0, -.1,0,0],3)];
  geo.morphAttributes.normal=[new T.Float32BufferAttribute([0,.4,0, .2,0,0, 0,0,0],3)];
  const mesh=new T.SkinnedMesh(geo),base=new T.Bone(),child=new T.Bone();
  mesh.add(base);
  base.add(child);
  child.position.y=.08;
  mesh.position.set(-.1,.15,.23);
  mesh.bind(new T.Skeleton([base,child]));
  mesh.position.z+=.9;
  base.rotation.y=.4;
  child.rotation.z=-.2;
  mesh.updateMatrixWorld(true);
  mesh.morphTargetInfluences[0]=.55;
  for(const relative of [true,false]){
    geo.morphTargetsRelative=relative;
    const {position,normal}=bakeVertices(mesh);
    for(let i=0;i<3;i++){
      const expected=mesh.getVertexPosition(i,new T.Vector3());
      assert.ok(expected.distanceTo(new T.Vector3().fromArray(position,i*3))<1e-6);
      assert.ok(Math.abs(new T.Vector3().fromArray(normal,i*3).length()-1)<1e-6);
    }
  }
});
