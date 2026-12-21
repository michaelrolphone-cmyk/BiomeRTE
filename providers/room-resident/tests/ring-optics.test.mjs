import {test} from 'node:test';
import assert from 'node:assert/strict';
import {Scene, Vector3, PerspectiveCamera} from 'three';
import {buildBody} from '../web/body.js';
import {setLens} from '../web/optics.js';
import {ringPose} from '../web/bedroom.js';
import {createStudio} from '../web/film.js';

const stand={support:'floor',x:-.94,z:2.1,baseY:0,height:46,pan:145,tilt:-12,
  on:true,brightness:42,kelvin:3600,mounted:true};
const state={phoneHeld:false,ringLight:stand,posture:'standing',action:'photo',progress:1,
  clock:0,platform:0,x:0,z:.76,yaw:-.6,lens:'front',outfit:'rose'};
function close(a,b){
  assert.ok(a.distanceTo(b)<1e-6,JSON.stringify({actual:a,expected:b}));
}
function checkCamera(camera,light,front){
  const {position,quaternion}=ringPose(light);
  const origin=front?new Vector3(0,.067,.0052):new Vector3(-.023,.057,-.008);
  close(camera.getWorldPosition(new Vector3()),origin.applyQuaternion(quaternion).add(position));
  close(camera.getWorldDirection(new Vector3()),new Vector3(0,0,front?1:-1).applyQuaternion(quaternion));
}

test('both lenses stay in the clamp across resident transforms and return to hand',()=>{
  const body=buildBody(new Scene(),{preview:true}),camera=new PerspectiveCamera();
  const phonePosition=()=>body.phone.getWorldPosition(new Vector3());
  for(const lens of ['front','rear',undefined]){
    for(const pose of [{},{yaw:2.4,x:-1,z:1.2,platform:.32,action:'walk'},{posture:'sitting',yaw:1.7}]){
      const s={...state,...pose,lens};
      body.update(s,3.8);
      setLens(camera,body,s);
      checkCamera(camera,stand,lens!=='rear');
    }
  }
  // Approach the cradle at chest height. The shoulders lean forward
  // during the transfer, and return when the hand releases the phone.
  const exchange={...stand,x:0,z:.44,pan:180,tilt:0,height:(1.08-.2)/.0254,mounted:false};
  const held={...state,x:0,z:0,yaw:0,phoneHeld:true,action:'ring_light',ringLight:exchange};
  body.update(held,1);
  const hand=phonePosition(),center=ringPose(exchange).position;
  assert.ok(center.distanceTo(hand)>.1);
  const forward=[];
  for(const ringPhoneMix of [0,.25,.5,.75,1]){
    body.update({...held,ringPhoneMix},1);
    const p=phonePosition();
    if(forward.length)assert.ok(p.distanceTo(center)<forward.at(-1).distanceTo(center));
    forward.push(p);
  }
  close(forward[0],hand);
  close(forward.at(-1),center);
  for(const ringPhoneMix of [1,.75,.5,.25,0]){
    body.update({...held,ringPhoneMix},1);
    close(phonePosition(),forward.pop());
  }
});

test('studio replay keeps the original mounted lens fixed through a recording',async t=>{
  const before=globalThis.document;
  const ctx=new Proxy({}, {get:()=>()=>({addColorStop(){}})});
  globalThis.document={createElement:()=>({getContext:()=>ctx,toBlob:f=>f(new Blob(['png']))})};
  t.after(()=>{globalThis.document=before});
  const job={state:{...state,objects:{},ringLight:{...stand}},frames:2,fps:24,lens:'front'};
  const studio=await createStudio(job);
  job.state.ringLight.height=0;
  for(const i of [0,1]){
    const packet=Buffer.from(await (await studio.frame(i)).arrayBuffer());
    const meta=JSON.parse(packet.toString('utf8',4,4+packet.readUInt32LE(0)));
    const camera=new PerspectiveCamera();
    camera.matrix.fromArray(meta.camera.matrix);
    camera.matrix.decompose(camera.position,camera.quaternion,camera.scale);
    checkCamera(camera,stand,true);
    assert.ok(meta.lights.some(l=>l.type==='SpotLight' && l.intensity>0));
  }
});
