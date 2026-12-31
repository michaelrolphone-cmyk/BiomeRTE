import {test} from 'node:test';
import assert from 'node:assert/strict';
import {Box3,PerspectiveCamera,Scene,Vector3} from 'three';
import {buildBody} from '../web/body.js';
import {setLens} from '../web/optics.js';

const scene=new Scene(),body=buildBody(scene),camera=new PerspectiveCamera();
const point=(node,x=0,y=0,z=0)=>node.localToWorld(new Vector3(x,y,z));
const near=(a,b)=>assert.ok(Math.abs(a-b)<1e-6,a+' versus '+b);
function expose(options,clock=1){
  const state={phoneHeld:true,action:'photo',progress:1,clock,...options};
  body.update(state,clock);
  const focus=setLens(camera,body,state);
  near(focus,camera.focus);
  near(camera.aspect,9/16);
  assert.equal(camera.parent,body.phone);
  return focus;
}

test('front lens is in the bezel, framing the whole head and focusing on the eyes',()=>{
  const head=body.root.getObjectByName('Head');
  for(const posture of ['standing','sitting'])for(const yaw of [0,.37,Math.PI,-2.29]){
    const focus=expose({posture,yaw,x:.62,z:-1.1,lens:'front'});
    near(point(camera).distanceTo(point(body.phone,0,.067,.0052)),0);
    const eyes=point(head,0,.093,.116);
    near(-camera.worldToLocal(eyes.clone()).z,focus);
    const p=eyes.project(camera);
    assert.ok(Math.abs(p.x)<.02 && p.y>.24 && p.y<.35);
    assert.ok(body.eyes.worldToLocal(point(camera)).normalize().z<-.985);
    const bounds=new Box3();
    head.traverseVisible(node=>{
      if(!node.isMesh)return;
      for(let i=0;i<node.geometry.attributes.position.count;i++){
        const world=node.localToWorld(node.getVertexPosition(i,new Vector3()));
        bounds.expandByPoint(world.project(camera));
      }
    });
    assert.ok(bounds.min.x>-.97 && bounds.max.x<.97);
    assert.ok(bounds.max.y<.98 && bounds.max.y>.63);
    assert.ok(bounds.min.z>-1 && bounds.max.z<1);
  }
});

test('switching back preserves rear-lens optical center, orientation and mirror focus',()=>{
  expose({lens:'front'});
  for(const [x,z,yaw,axis,plane] of [[1.54,.48,Math.PI/2,'x',2.9],[.12,-1.54,Math.PI,'z',-2.335]]){
    const focus=expose({x,z,yaw});
    near(camera.fov,83);
    near(point(camera).distanceTo(point(body.phone,-.023,.057,-.008)),0);
    const forward=new Vector3(Math.sin(yaw),0,Math.cos(yaw));
    near(camera.getWorldDirection(new Vector3()).dot(forward),1);
    const image=point(body.eyes,0,0,.022);
    image[axis]=2*plane-image[axis];
    near(image.sub(point(camera)).dot(forward),focus);
    assert.ok(focus>Math.abs(plane-point(camera)[axis]));
  }
  // Outside both apertures the room stays in focus.
  near(expose({lens:'rear',x:1.54,z:1.4,yaw:Math.PI/2}),2.5);
});

test('video motion follows the actual moving hand and can be replayed by clock',()=>{
  for(const lens of ['front','rear']){
    const centered={lens,captureKind:'video'};
    let previous,first,travel=0;
    for(let i=0;i<=48;i++){
      expose(centered,18+i/24);
      const position=point(camera);
      if(i===0) first=position;
      else {
        const step=position.distanceTo(previous);
        assert.ok(step<.003);
        travel+=step;
      }
      if(lens==='front')assert.ok(Math.abs(point(body.eyes).project(camera).x)<.045);
      const hand=point(body.root.getObjectByName('LeftHand'));
      assert.ok(hand.distanceTo(point(body.phone))<.11);
      previous=position;
    }
    assert.ok(travel>.008);
    expose(centered,18);
    near(point(camera).distanceTo(first),0);
  }
});
