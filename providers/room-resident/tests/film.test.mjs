import {test} from 'node:test';
import assert from 'node:assert/strict';
import {webcrypto} from 'node:crypto';
import * as T from 'three';
import {preparePortraitHair} from '../web/portrait_hair.js';
import {bakeVertices,createStudio,garmentCorners,geometryChanged,inventory,encode,projectPose,projectReflections,fibreOptics} from '../web/film.js';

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
    for(const key of ['position','normal','index','color','uv','rest','pattern','collapsed'])if(m[key])spans.push(m[key]);
    if(m.strands)spans.push(m.strands.guide,m.strands.variation,m.strands.pigment);
    if(!m.position)continue;
    const count=m.position[1]/12;
    assert.ok(count>0 && Number.isInteger(count));
    assert.equal(m.normal[1],count*12);
    if(m.uv)assert.equal(m.uv[1],count*8);
    if(m.color)assert.equal(m.color[1],count*12);
    if(m.index){
      assert.equal(m.index[1]%12,0);
      for(let i=0;i<m.index[1];i+=4)assert.ok(data.readUInt32LE(start+m.index[0]+i)<count);
    }else if(!meta.index)assert.equal(count%3,0); // deltas reuse the initial index buffer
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

test('pose coordinates share the camera projection and captured frame index',async t=>{
  canvases(t);
  const camera=new T.PerspectiveCamera(90,1,.1,100);
  const q=projectPose({center:[0,0,-2],right:[1,0,-2],behind:[0,0,2]},camera,100,100);
  assert.deepEqual(q.center.pixel,[50,50]);
  assert.ok(Math.abs(q.right.pixel[0]-75)<1e-9);
  assert.equal(q.behind.inFrame,false);
  const job={...shot(),width:320,height:568,controlData:'union-v1'};
  const studio=await createStudio(job,()=>assert.fail('Unexpected model fetch'));
  const first=await unpack(await studio.frame(0)),second=await unpack(await studio.frame(1));
  assert.ok(first.pose.Pelvis&&first.pose.UpperArmL&&first.pose.FootR);
  assert.ok(Object.values(first.pose).every(j=>j.pixel.every(Number.isFinite)&&j.world.length===3));
  assert.ok(second.pose&&second.index===1);
});

test('mirror pose comes from the finite actual reflector, not direct camera projection',()=>{
  const camera=new T.PerspectiveCamera(90,1,.1,100);
  camera.updateMatrixWorld(true);
  const mirror=new T.Mesh(new T.PlaneGeometry(2,2),new T.MeshBasicMaterial({side:T.DoubleSide}));
  mirror.position.z=-4;mirror.updateMatrixWorld(true);
  const points={UpperArmR:[0,0,2],UpperArmL:[20,0,2]};
  const out=projectReflections(points,camera,[mirror],100,100);
  assert.equal(out.length,1);
  assert.equal(out[0].joints.UpperArmR.inFrame,true);
  assert.equal(out[0].joints.UpperArmL.inFrame,false);
  assert.deepEqual(out[0].joints.UpperArmR.world,[0,0,-10]);
  assert.equal(projectPose(points,camera,100,100).UpperArmR.inFrame,false);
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

test('the studio captures visible hair guides, lit roots, gaze and moving lips',async()=>{
  const scene=new T.Scene(),camera=new T.PerspectiveCamera();
  const body={root:new T.Group()},room={root:new T.Group()},expression=new T.Group();
  scene.add(body.root,room.root);
  expression.name='Expression';
  const part=(name,material)=>{
    const o=new T.Mesh(new T.PlaneGeometry(),material);
    o.name=name;
    return o;
  };
  const hair=part('HairLoose'),inactive=part('HairBraid');
  hair.userData.system=hair.name;
  inactive.userData.system=inactive.name;
  inactive.visible=false;

  const g=new T.InstancedBufferGeometry();
  g.setAttribute('position',new T.Float32BufferAttribute(new Float32Array(18),3));
  for(const [key,values] of [['guide24',[0,2,2,.4]],['variation24',[.08,.7,.3,.1]],
                          ['pigment24',[.5,.4,.2,0]]]){
    g.setAttribute(key,new T.InstancedBufferAttribute(new Float32Array(values),4));
  }
  const head=new T.Matrix4(),mat=new T.ShaderMaterial({uniforms:{toHead24:{value:head}}});
  const detail=new T.Mesh(g,mat);
  detail.name='Silk fibres · HairLoose';
  const crown=part('Crown detail',new T.MeshBasicMaterial({transparent:true,opacity:.64}));
  const eye=part('Globe.R'),mouth=part('Mouth lining');
  expression.add(crown,eye,mouth);
  body.root.add(detail,inactive,expression,hair);
  scene.updateMatrixWorld(true);

  const cast=inventory(scene,body,room);
  const frame=async i=>unpack(await encode(i,camera,.4,cast,'front'));
  const first=await frame(0);
  assert.equal(first.meshes.length,4);
  const find=(f,o)=>f.meshes.find(m=>m.name.endsWith(o.name));
  assert.ok(!find(first,detail)&&!find(first,inactive));
  const ribbon=find(first,hair);
  assert.equal(ribbon.strands.points,3);
  for(const field of ['guide','variation','pigment'])assert.equal(ribbon.strands[field][1],16);
  assert.equal(find(first,crown).material.unlit,false);
  assert.equal(find(first,crown).material.system,'HairCommon');
  assert.equal(find(first,crown).material.opacity,.64);

  head.makeRotationY(.46);
  eye.rotation.x=.34;
  mouth.geometry.attributes.position.setY(2,.04);
  mouth.geometry.attributes.position.needsUpdate=true;
  scene.updateMatrixWorld(true);
  const next=await frame(1);
  assert.equal(find(next,hair).strands,undefined);
  assert.ok(find(next,hair).position);
  assert.deepEqual(find(next,hair).toHead,head.toArray());
  assert.notDeepEqual(find(next,hair).toHead,ribbon.toHead);
  assert.notDeepEqual(find(next,eye).matrix,find(first,eye).matrix);
  assert.ok(find(next,mouth).position);
  assert.equal(find(next,crown),undefined);
});

test('compact video deltas reconstruct each hidden and reopened garment corner exactly',async()=>{
  const scene=new T.Scene(),camera=new T.PerspectiveCamera();
  const body={root:new T.Group()},room={root:new T.Group()};
  scene.add(body.root,room.root);
  const g=new T.PlaneGeometry(1,1,2,2),panel=new T.Mesh(g);
  panel.userData.system='Top';
  body.root.add(panel);
  const pattern=g.userData.garmentPattern=g.index.array.slice();
  const cast={...inventory(scene,body,room),video:true};
  const positions=g.attributes.position.array,normals=g.attributes.normal.array;
  async function frame(i,hidden){
    const active=Array.from({length:pattern.length/3},(_,j)=>j).filter(j=>!hidden.includes(j));
    g.userData.sourceTriangles=Int32Array.from(active);
    g.index.count=active.length*3;
    positions[2]+=1;
    normals[1]+=i/10;
    const blob=await encode(i,camera,.5,cast,'front');
    const {meshes:[item]}=await unpack(blob);
    const data=await blob.arrayBuffer();
    const begin=4+new DataView(data).getUint32(0,true);
    const values=([start,n],type=Float32Array)=>new type(data.slice(begin+start,begin+start+n));
    return {item,values};
  }
  const first=await frame(0,[0,4,7]);
  const order=first.values(first.item.pattern,Uint32Array);
  assert.deepEqual([...order],[...pattern]);
  assert.equal(first.item.patternVertices,positions.length/3);
  assert.notDeepEqual(first.values(first.item.rest),first.values(first.item.position));
  assert.deepEqual(first.values(first.item.rest),garmentCorners(g,positions,3));
  for(const [i,hidden] of [[1,[1,2,6]],[2,[]]]){
    const {item,values}=await frame(i,hidden);
    assert.equal(item.compact,true);
    assert.ok(item.position[1]<first.item.position[1]);
    const collapsed=item.collapsed?[...values(item.collapsed,Uint32Array)]:[];
    assert.deepEqual(collapsed,hidden);
    for(const key of ['position','normal']){
      const ids=order.slice();
      if(key==='position')for(const j of collapsed)ids[3*j+1]=ids[3*j+2]=ids[3*j];
      const src=values(item[key]),expanded=new Float32Array(ids.length*3);
      ids.forEach((v,k)=>expanded.set(src.subarray(v*3,v*3+3),k*3));
      assert.deepEqual(expanded,garmentCorners(g,g.attributes[key].array,3,key==='position'));
    }
  }
  pattern[0]=pattern[1];
  const {item}=await frame(3,[4]);
  assert.equal(item.compact,undefined);
  assert.equal(item.position[1],first.item.position[1]);
});

test('recorded timeline changes physical pose, camera and lighting instead of replaying a stationary photo',async t=>{
  canvases(t);
  const job={...shot(),width:320,height:568,controlData:'union-v1'};
  job.state={...job.state,action:'wait',target:'',progress:0};
  job.timeline=[{set:{},remove:[]},{set:{clock:23.4+1/24,x:.74,z:.72,action:'walk',progress:.5,room:{...job.state.room,ceiling:10}},remove:[]}];
  const studio=await createStudio(job,()=>assert.fail('Do not load external data'));
  const first=await unpack(await studio.frame(0));
  const second=await unpack(await studio.frame(1));
  assert.notDeepEqual(first.camera.matrix,second.camera.matrix);
  assert.notDeepEqual(first.pose.Pelvis.world,second.pose.Pelvis.world);
  assert.equal(first.lights.find(l=>l.name==='ceiling').intensity,2.7);
  assert.equal(second.lights.find(l=>l.name==='ceiling').intensity,2.7*10/35);
});


test('frozen packets preserve each authored material sidedness',async ()=>{
  const camera=new T.PerspectiveCamera(50,1,.1,10);
  const parts=[T.FrontSide,T.BackSide,T.DoubleSide].map((side,id)=>{
    const mat=new T.MeshStandardMaterial({side});
    const mesh=new T.Mesh(new T.PlaneGeometry(),mat);
    mesh.updateMatrixWorld(true);
    return {id,mesh,mat,name:'neutral'+id};
  });
  const doc=await unpack(await encode(0,camera,2,{parts,lights:[]},'owner'));
  assert.deepEqual(doc.meshes.map(m=>m.material.side),['front','back','double']);
});


test('authored hair response exports separate scene-linear gain without changing pigment',async()=>{
  const scene=new T.Scene(),camera=new T.PerspectiveCamera(),body={root:new T.Group()},room={root:new T.Group()};
  scene.add(body.root,room.root);
  const g=new T.BufferGeometry(),position=new Float32Array([0,660,0,0,660,1,0,660,2]);
  g.setAttribute('position',new T.BufferAttribute(position,3));
  const pigment=new Float32Array([.335,.232,.110,.09,.043,.02,.55,.48,.35]);
  g.setAttribute('color',new T.BufferAttribute(pigment,3));
  g.setAttribute('strandLine',new T.BufferAttribute(new Float32Array([0,1,0,4,0,1,0,4,0,1,0,0]),4));
  g.userData.roomFibreOptics={profile:'strand-response-v1',headInverse:new T.Matrix4(),localLight:new T.Vector3(0,1,0)};
  const hair=new T.Mesh(g,new T.MeshStandardMaterial({vertexColors:true}));hair.name='Neutral hair';hair.userData.system='HairLoose';body.root.add(hair);
  scene.updateMatrixWorld(true);
  const response=fibreOptics({mesh:hair},position);
  const reference=.2126*1.84+.7152*1.81+.0722*1.75;
  assert.ok(Math.abs(response.gain[0]-reference)<1e-6);
  assert.equal(response.gain[1],response.gain[0]);assert.equal(response.gain[2],1);
  assert.deepEqual([...response.mask],[1,1,0]);
  const blob=await encode(0,camera,3,inventory(scene,body,room),'rear'),buf=Buffer.from(await blob.arrayBuffer());
  const start=4+buf.readUInt32LE(0),meta=JSON.parse(buf.toString('utf8',4,start)),part=meta.meshes.find(m=>m.name.endsWith('Neutral hair'));
  const span=part.hairOptics.gain,raw=new Float32Array(buf.buffer.slice(buf.byteOffset+start+span[0],buf.byteOffset+start+span[0]+span[1]));
  assert.deepEqual([...raw],[...response.gain]);
  assert.deepEqual([...g.attributes.color.array],[...pigment]);
  delete g.userData.roomFibreOptics;
  assert.equal(fibreOptics({mesh:hair},position),null);
});


test('source renderer omits dense fibre pass without omitting authored ribbon optics',()=>{
  const model=new T.Group(),head=new T.Group();model.add(head);
  const mesh=new T.Mesh(new T.PlaneGeometry(1,1),new T.MeshStandardMaterial());
  model.add(mesh);let installed=0;
  const kit={surfaceFibres:null,hairLight(part){
    // Neutral fixture represents the authored shader capability.
    const lockFalloff24=1,tint24=1;
    installed+=lockFalloff24*tint24;
    const n=part.o.geometry.attributes.position.count;
    part.o.geometry.setAttribute('strandLine',new T.BufferAttribute(new Float32Array(n*4).fill(1),4));
  }};
  const refresh=preparePortraitHair(kit,model,[{k:'HairLoose',o:mesh}],{root:head});
  assert.equal(installed,1);assert.equal(typeof refresh,'function');
  model.updateMatrixWorld(true);refresh();
  assert.equal(mesh.geometry.userData.roomFibreOptics.profile,'strand-response-v1');
  assert.equal(model.getObjectByName('Portrait hair detail').children.length,0);
});
