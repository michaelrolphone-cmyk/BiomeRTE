import {test} from 'node:test';
import assert from 'node:assert/strict';
import {Box3, Euler, Scene, Vector3} from 'three';
import {buildBedroom, closetPose} from '../web/bedroom.js';
import catalog from '../web/objects.json' with {type:'json'};

const vector=(...xyz)=>new Vector3(...xyz);
const center=id=>vector(...catalog[id].center);
const near=(a,b,label)=>assert.ok(a.distanceTo(b)<1e-6,
  label+' '+a.toArray()+' differs from '+b.toArray());
const position=node=>node.getWorldPosition(vector());
function setup(t,lite=true){
  const context=new Proxy({},{get:()=>()=>({addColorStop(){}})});
  const previous=globalThis.document;
  globalThis.document={createElement:()=>({getContext:()=>context})};
  try {
    const room=buildBedroom(new Scene(),{domElement:{dataset:{lite:String(lite)}},shadowMap:{}});
    t.after(room.dispose);
    room.usePrivateWardrobe('Portrait');
    room.update({outfit:'Pink'});
    return room;
  } finally { globalThis.document=previous; }
}

for(const lite of [true,false])test('each catalog assembly moves at its measured origin, lite='+lite,t=>{
  const {object,root,update}=setup(t,lite);
  const ids=Object.keys(catalog).filter(id=>id!=='phone'); // The handset is in body.js.
  const meshes=new Set();
  for(const id of ids){
    const node=object(id);
    assert.equal(node.userData.roomObject,id);
    near(position(node),center(id),id);
    assert.ok(catalog[id].mass>0 && catalog[id].size.every(value=>value>0));
    const bounds=new Box3().setFromObject(node,true);
    assert.ok(!bounds.isEmpty(),id);
    assert.ok(bounds.getCenter(vector()).distanceTo(center(id))<.035,id+' physics origin');
    node.traverse(mesh=>{
      if(!mesh.isMesh)return;
      assert.ok(!meshes.has(mesh),id+' has an independently transformed batch');
      meshes.add(mesh);
    });
  }
  const rest=new Map([...meshes].map(mesh=>[mesh,position(mesh)]));
  const shift=vector(.052,.113,-.195);
  const objects=Object.fromEntries(ids.map(id=>[id,[...center(id).add(shift).toArray(),0]]));
  update({objects,outfit:'Pink'});
  for(const mesh of meshes)near(position(mesh),rest.get(mesh).clone().add(shift),mesh.name);
  update({outfit:'Pink'});
  for(const mesh of meshes)near(position(mesh),rest.get(mesh),mesh.name);
  assert.equal(root.getObjectByName('Outfit Pink').visible,false);
  assert.equal(root.getObjectByName('Outfit Berry').visible,true);
});

test('carried contents, mirrors, bulbs and clock hands retain independent transforms',t=>{
  const {root,object,update,mirrors}=setup(t);
  const light=root.getObjectByName('vanity');
  const before=[mirrors[1],light,object('cup'),object('brush_5')].map(position);
  const offset=vector(.14,.01,.58);
  const dest=center('vanity').add(offset);
  const yaw=-.32;
  const rotation=new Euler(0,yaw,0,'YXZ');
  const transform=p=>p.clone().sub(center('vanity')).applyEuler(rotation).add(dest);
  const objects={vanity:[...dest.toArray(),yaw],perfume_2:[0,.12,1.1,.7]};
  update({objects,hour:2.35});
  for(const [i,node] of [mirrors[1],light,object('cup'),object('brush_5')].entries()){
    near(position(node),transform(before[i]),node.name);
  }
  near(position(object('perfume_2')),vector(0,.12,1.1),'separate object');
  near(position(object('clock')),center('clock'),'unrelated object');
  const clock=object('clock').children[0];
  const hourHand=clock.children.at(-2);
  const angle=hourHand.rotation.z;
  update({hour:4.35,objects:{clock:[1,2,0,.77]}});
  assert.notEqual(hourHand.rotation.z,angle);
  near(position(hourHand),vector(2.898,1.952,-.984).sub(center('clock'))
    .applyEuler(new Euler(0,.77,0)).add(vector(1,2,0)),'clock hand');
});

test('brush tip follows the simulated yaw and pitch with no second cosmetic hidden',t=>{
  const {object,update}=setup(t);
  const [x,y,z,yaw,pitch]=[.14,1.41,-1.93,Math.PI,-1.16];
  update({action:'apply',progress:.52,grip:{id:'brush'},objects:{brush:[x,y,z,yaw,pitch]}});
  const tip=object('brush').localToWorld(vector(0,.10,0));
  near(tip,vector(0,.10,0).applyEuler(new Euler(pitch,yaw,0,'YXZ')).add(vector(x,y,z)),'tip');
  assert.ok(object('lipstick').visible && object('brush').visible && object('pad').visible);
  update({action:'apply',progress:.52});
  assert.equal(object('lipstick').visible,false,'legacy cast carries its own lipstick');
});

test('wardrobe reach points track both a moved cabinet and a separately carried hanger',t=>{
  const {root,update}=setup(t);
  const outfit=root.getObjectByName('Outfit Sport');
  const objects={closet:[1,1.213,-1.79,.82]};
  for(const moved of [false,true]){
    if(moved)objects.outfit_sport=[1,1.52,-1.08,-1.1];
    for(const t of [0,.38,.5]){
      const slot=closetPose('Sport',t,objects);
      update({objects,outfit:'Pink',action:'change',target:'Sport',progress:t});
      near(position(outfit),vector(slot.x,slot.y,slot.z),'sleeve');
    }
    update({objects,outfit:'Sport'});
    assert.equal(outfit.visible,false);
  }
});

test('older shutter recipes replay without new props and new recipes keep the captured object poses',async t=>{
  const {createStudio}=await import('../web/film.js');
  const context=new Proxy({},{get:()=>()=>({addColorStop(){}})});
  const previous=globalThis.document;
  globalThis.document={createElement:()=>({getContext:()=>context,toBlob:done=>done(new Blob(['stub']))})};
  t.after(()=>{globalThis.document=previous});
  const state={clock:1,phoneHeld:true,outfit:'rose',posture:'standing',x:.1,z:.12,yaw:.1,lamp:true};
  const shot={state,frames:1,fps:24,lens:'front'};
  async function render(){
    const scene=await createStudio(shot,()=>assert.fail('No model in test'));
    if(state.objects)state.objects.brush[0]=2.2;
    const bytes=Buffer.from(await (await scene.frame(0)).arrayBuffer());
    return JSON.parse(bytes.toString('utf8',4,4+bytes.readUInt32LE())).meshes;
  }
  const earlier=await render();
  assert.ok(!earlier.some(m=>/Folding stepladder|Makeup brush/.test(m.name)));
  const delta=vector(.14,.2,.29);
  state.objects={brush:[...center('brush').add(delta).toArray(),0]};
  const fresh=await render();
  assert.ok(fresh.some(m=>m.name.includes('Folding stepladder')));
  assert.ok(!fresh.some(m=>/Paddle hairbrush|Study desk|Course textbook/.test(m.name)));
  state.roomInventoryVersion='college-v1';
  const modern=await render();
  for(const name of ['Paddle hairbrush','Study desk','Course textbook'])
    assert.ok(modern.some(m=>m.name.includes(name)),name+' frozen in new capture');

  const brush=fresh.find(m=>m.name.includes('Makeup brush'));
  near(vector(...brush.matrix.slice(12,15)),delta,'frozen brush');
});
