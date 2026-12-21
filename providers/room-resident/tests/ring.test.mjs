import {test} from 'node:test';
import assert from 'node:assert/strict';
import * as T from 'three';
import {buildBedroom,ringPose} from '../web/bedroom.js';
import {inventory,encode} from '../web/film.js';

const setup={x:1,z:.6,baseY:0,height:0,pan:0,tilt:0,kelvin:2700,brightness:75,on:true};
const vec=(...p)=>new T.Vector3(...p);
const near=(a,b)=>assert.ok(Math.abs(a-b)<1e-6,`${a} ≠ ${b}`);
function fixture(t,lite){
  const ctx=new Proxy({}, {get:()=>()=>({addColorStop(){}})});
  const previous=globalThis.document;
  globalThis.document={createElement:()=>({getContext:()=>ctx})};
  const room=buildBedroom(new T.Scene(),{shadowMap:{},domElement:{dataset:{lite:String(lite)}}});
  globalThis.document=previous;
  t.after(room.dispose);
  const base=room.root.getObjectByName('Ring light'),beam=base.getObjectByName('Ring LED');
  const head=base.getObjectByName('Phone mount');
  function set(ringLight){
    room.update({ringLight,lamp:false});
    room.root.updateMatrixWorld(true);
  }
  return {room,base,head,beam,set};
}

for(const lite of [true,false]){
  test('stand rests on its support, pivots with the phone and keeps both lenses clear, lite='+lite,t=>{
    const {base,head,beam,set}=fixture(t,lite);
    assert.equal(base.visible,false);
    for(const cfg of [setup,{...setup,x:-.5,z:-2,baseY:.78,pan:-37,tilt:-90,height:0},
        {...setup,pan:90,tilt:0,height:84},{...setup,pan:180,tilt:90,height:32.5}]){
      set(cfg);
      const {position,quaternion}=ringPose(cfg);
      const expected=vec(cfg.x,cfg.baseY+.20+.0254*cfg.height,cfg.z);
      near(position.distanceTo(expected),0);
      near(head.getWorldPosition(vec()).distanceTo(expected),0);
      near(head.getWorldQuaternion(new T.Quaternion()).angleTo(quaternion),0);
      const axis=beam.target.getWorldPosition(vec()).sub(beam.getWorldPosition(vec())).normalize();
      near(axis.distanceTo(vec(0,0,1).applyQuaternion(quaternion)),0);
      near(axis.y,Math.sin(cfg.tilt*Math.PI/180));
      if(cfg.pan===90)near(axis.x,1);
      const bounds=new T.Box3().setFromObject(base,true);
      near(bounds.min.y,cfg.baseY);
      if(cfg.height===84)near(bounds.max.y,expected.y+.1702); // includes the brass lip
      for(const side of [1,-1]){
        const lens=side===1?vec(0,.067,.0052):vec(-.023,.057,-.008);
        lens.applyQuaternion(quaternion).add(position);
        for(const x of [-.51,0,.51])for(const y of [-.89,0,.89]){
          const ray=vec(x,y,side).normalize().applyQuaternion(quaternion);
          // At ±90° the downward-facing camera can photograph the base
          // itself. Check lens clearance through the mount in that case.
          const far=cfg.tilt===0 ? Infinity : .14;
          assert.equal(new T.Raycaster(lens,ray,0,far).intersectObject(base,true).length,0);
        }
      }
    }
    set(undefined);
    assert.equal(base.visible,false);
  });
}

test('independent LED power, tone, diffuser and aim transfer to the studio packet',async t=>{
  const {room,base,head,beam,set}=fixture(t,true);
  const diffuser=head.children.find(o=>o.material?.name==='Ring diffuser').material;
  set({...setup,on:false});
  assert.equal(base.visible,true);
  assert.equal(beam.intensity,0);
  assert.equal(diffuser.emissiveIntensity,0);
  set({...setup,brightness:0});
  assert.equal(beam.intensity,0);
  set({...setup,brightness:100});
  const power=beam.intensity,warm=beam.color.clone();
  assert.ok(power>0 && warm.r>warm.b);
  set({...setup,height:48,pan:40,tilt:-22,brightness:50,kelvin:6500});
  near(beam.intensity,power/2);
  assert.ok(beam.color.b>warm.b && beam.color.equals(diffuser.emissive));
  const blob=await encode(0,new T.PerspectiveCamera(),1,inventory(base,{},room),'front');
  const bytes=Buffer.from(await blob.arrayBuffer());
  const doc=JSON.parse(bytes.toString('utf8',4,4+bytes.readUInt32LE(0)));
  assert.equal(doc.lights.length,1);
  const [led]=doc.lights;
  assert.equal(led.type,'SpotLight');
  near(led.angle,beam.angle);
  near(led.penumbra,beam.penumbra);
  near(led.intensity,power/2);
  assert.deepEqual(led.position,beam.getWorldPosition(vec()).toArray());
  assert.deepEqual(led.target,beam.target.getWorldPosition(vec()).toArray());
  assert.deepEqual(led.color,beam.color.toArray());
  const glow=doc.meshes.find(m=>m.material.name==='Ring diffuser').material;
  assert.deepEqual(glow.emissive,beam.color.clone().multiplyScalar(diffuser.emissiveIntensity).toArray());
});
