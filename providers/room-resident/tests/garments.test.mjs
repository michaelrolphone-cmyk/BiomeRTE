import {test} from 'node:test';
import assert from 'node:assert/strict';
import * as T from 'three';
import {garmentControls,laceTile} from '../web/garments.js';

test('lace scales to one third about the original seam without clipping the motif',()=>{
  let y=0,scale=1;
  const ctx=new Proxy({
    translate(x,dy){y+=dy*scale},
    scale(x,sy){scale*=sy}
  },{get:(obj,key)=>obj[key]??(()=>{})});
  const tile=laceTile({getContext:()=>ctx});
  const seam=.11;
  // Check the binding cord and the outermost arch against the full-size tile.
  for(const row of [0,21,163,329.5,365]){
    const oldV=(31+row*1.12)/512;
    const newV=(y+row*scale)/tile.height;
    assert.ok(Math.abs(newV-seam-(oldV-seam)/3)<1e-6);
    assert.ok(newV>0&&newV<1);
  }
});

function fixture(updates={}){
  const root=new T.Group();
  root.position.set(1.3,.72,-.5);
  root.rotation.y=1.2;
  const camera=new T.PerspectiveCamera(45,1,.01,10);
  camera.position.copy(root.localToWorld(new T.Vector3(0,0,1)));
  camera.lookAt(root.position);
  const item=()=>{
    const m=new T.Mesh(new T.PlaneGeometry(.3,.3),new T.MeshBasicMaterial());
    root.add(m);return m;
  };
  const shirt=item(),liner=item(),door=item();
  liner.position.z=-.01;
  door.position.z=.25;
  root.updateMatrixWorld(true);
  const contact15={
    drop(){this.pointer=null},
    setPointer(group,spot,binding){this.pointer={cursor:spot.clone(),group,binding};return true}
  };
  const sim={root,contact15,list:[
    {o:shirt,k:'Top',id:'Top|0',cloth:true,freeWorld:true},
    {o:liner,k:'Foundation'}]};
  const kit={
    dragPlane:(cam,hit)=>new T.Plane().setFromNormalAndCoplanarPoint(cam.getWorldDirection(new T.Vector3()),hit.point),
    groupFor:it=>it.k==='Top'?'tops':'unknown',
    wardrobe:{Pink:['Top','Band','Trousers'],Stripe:['Tee','Denim'],Swim:['Swim']},
    ...updates
  };
  const controls=garmentControls(kit,sim);
  controls.prepare({action:'wait'},'Pink',0);
  const send=(phase,x=0,id=1,objects=[])=>controls.input({id,x,y:0,phase},camera,objects);
  return {controls,contact15,send,shirt,door,liner,root,sim};
}

test('grab tracks a visible fabric point in the moving rig and releases only its owner',()=>{
  const {send,contact15,controls}=fixture();
  assert.equal(send('start'),true);
  assert.equal(controls.held,true);
  assert.equal(contact15.pointer.group,'tops');
  assert.ok(contact15.pointer.cursor.length()<1e-6);
  assert.equal(send('move',.2,2),false);
  assert.equal(send('end',0,2),false);
  assert.equal(send('move',.2),true);
  assert.ok(Math.abs(contact15.pointer.cursor.x*.0024-.2*Math.tan(Math.PI/8))<1e-5);
  assert.equal(send('cancel'),true);
  assert.equal(controls.held,false);
  assert.equal(contact15.pointer,null);
  assert.equal(send('move'),false);
});

test('triangle binding is resolved before selecting a limb plane in local space',()=>{
  const sample={k:12};
  const {send,contact15}=fixture({
    materialPoint(sim,item,group,hit){
      assert.ok(hit.face&&hit.barycoord);
      assert.equal(group,'tops');
      assert.ok(hit.point.length()<1e-6);
      return sample;
    },
    dragPlane(cam,hit,item,sim){
      assert.equal(sim.contact15.pointer.binding,sample);
      const eye=cam.getWorldPosition(new T.Vector3());
      assert.ok(eye.distanceTo(new T.Vector3(0,0,1))<1e-6);
      return new T.Plane().setFromNormalAndCoplanarPoint(eye,hit.point);
    }
  });
  assert.ok(send('start'));
  assert.equal(contact15.pointer.binding,sample);
  assert.ok(send('end'));
  const unmapped=fixture({materialPoint:()=>null});
  assert.equal(unmapped.send('start'),false);
  assert.equal(unmapped.controls.held,false);
});

test('hidden fabric, opaque lining, scene occlusion and out-of-frame input cannot be grabbed',()=>{
  const {send,door,liner,shirt,root}=fixture();
  assert.equal(send('start',0,1,[door]),false);
  assert.equal(send('start',NaN),false);
  assert.equal(send('start',2),false);
  shirt.visible=false;
  assert.equal(send('start'),false);
  shirt.visible=true;
  liner.position.z=.03;
  root.updateMatrixWorld(true);
  assert.equal(send('start'),false);
  liner.visible=false;
  door.visible=false;
  assert.equal(send('start',0,1,[door]),true);
});

test('changing clothes drops a grab, staggers separates, and never splits a one-piece',()=>{
  const {controls,send}=fixture();
  const state={action:'change',outfit:'Pink',target:'Stripe',progress:.6,phoneHeld:true};
  assert.ok(send('start'));
  controls.prepare(state,'Stripe',.6);
  assert.equal(controls.held,false);
  assert.equal(send('start'),false);
  assert.deepEqual(controls.layers(state,'Stripe'),['Tee','Band','Trousers']);
  assert.deepEqual(controls.layers({...state,progress:.72},'Stripe'),['Tee','Denim']);
  assert.deepEqual(controls.layers({...state,target:'Swim'},'Swim'),['Swim']);
  assert.equal(garmentControls({},{}),null);
});

test('a hand covering its cuff permits only a visible edge on the same cuff',()=>{
  const {sim,controls,send,door,root,contact15}=fixture({groupFor:()=> 'outer'});
  const sleeve=sim.list[0];
  Object.assign(sleeve,{id:'Pullover_ArmL|0',k:'Pullover',labels:[['Ribbed cuff.L',2,4]]});
  controls.prepare({action:'wait'},'Blush',0);
  // Seven projected pixels each way. A grip must land outside this object.
  const half=7*2*Math.tan(Math.PI/8)*(1-door.position.z)/512;
  door.scale.setScalar(half/.15);
  root.updateMatrixWorld(true);
  const press=()=>send('start',0,3,[door]);
  assert.equal(press(),false,'an unrelated occluder cannot trigger the rim search');
  door.name='Surface_HandR';
  assert.equal(press(),false,'wrong hand');
  door.name='Surface_HandL';
  sleeve.labels[0][0]='Relaxed sleeve.L';
  assert.equal(press(),false,'not the cuff');
  sleeve.labels[0][0]='Ribbed cuff.L';
  assert.ok(press());
  const p=contact15.pointer.cursor;
  assert.ok(Math.hypot(p.x,p.y)*.0024>half/(1-door.position.z));
  assert.ok(send('end',0,3));
  door.scale.setScalar(1);
  root.updateMatrixWorld(true);
  assert.equal(press(),false,'fully hidden cuff');
});
