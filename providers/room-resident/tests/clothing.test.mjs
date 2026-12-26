import {test} from 'node:test';
import assert from 'node:assert/strict';
import * as T from 'three';
import {garmentControls} from '../web/garments.js';

function fixture(){
  const root=new T.Group(),joints={digitEdits:{}};
  function bone(id,parent,x,y,z=0){
    const b=joints[id]=new T.Bone();
    parent.add(b);b.position.set(x,y,z);
    return b;
  }
  const pelvis=bone('Pelvis',root,0,.84);
  const chest=bone('Chest',pelvis,0,.25);
  bone('Head',chest,0,.32);
  for(const side of ['L','R']){
    const arm=bone('UpperArm'+side,chest,side==='L'?.12:-.12,.195);
    bone('Elbow'+side,arm,0,-.23);
    bone('Hand'+side,bone('Forearm'+side,arm,0,-.23),0,-.21);
    for(const key of ['Thumb','Index','Middle','Ring','Little'])joints.digitEdits[key+side]=[0,0,0,0];
  }
  const contact15={
    drop(){this.pointer=null},
    setPointer(group,spot){this.pointer={group,cursor:spot.clone()};return true}
  };
  const piece=(k,label,side=1)=>{
    const o=new T.Mesh(new T.PlaneGeometry(.5,.5),new T.MeshBasicMaterial());
    root.add(o);
    return {k,o,id:k+'|0',cloth:true,labels:[[label,1,1]],
      source:[side*.075,1.34,0],freeWorld:new Float32Array(3)};
  };
  const left=piece('Top','Strap'),right=piece('Top','Strap',-1);
  const waist=piece('Band','Elastic waist');
  const weave={tension:1};
  const sim={root,joints,contact15,weave,list:[left,right,waist]};
  const controls=garmentControls({
    wardrobe:{Pink:['Top','Band'],Short:['Top','Band'],Swim:['Swim']},
    groupFor:()=> 'tops',
    dragPlane:()=>new T.Plane(new T.Vector3(0,0,1),0)
  },sim);
  function fit(up=0,out=0){
    controls.prepare({action:'wait'},'Pink',0);
    root.updateMatrixWorld(true);
    function place(item,bone,x,y){
      new T.Vector3(x,y,.05).applyMatrix4(bone.matrixWorld).divideScalar(.0024).toArray(item.freeWorld);
    }
    place(left,chest,38*.0024+out*.001,103*.0024+up*.001);
    place(right,chest,-38*.0024-out*.001,103*.0024);
    place(waist,pelvis,0,21*.0024+up*.001);
    controls.finish({action:'wait'},0,.05);
    return controls.fit();
  }
  for(let i=0;i<6;i++)assert.equal(fit(),null);
  return {controls,contact15,joints,fit,root,chest,left,right,waist,weave};
}

test('loose shorts use a firmer casing and a two-handed lift while both hands are free',()=>{
  const {controls,contact15,fit,weave}=fixture();
  fit(-50);
  const mat={mu:.5,band:.935,mass:.14},g={mat};
  weave.stretch={groups:[{key:'Shorts',g}]};
  const state={action:'wait',outfit:'Short'};
  controls.prepare(state,'Short',0);
  controls.finish(state,0,.05);
  assert.deepEqual(mat,{mu:.5,band:.935,mass:.14});
  assert.deepEqual(g.mat,{mu:.75,band:.895,mass:.14});
  assert.ok(weave.tension>1);
  const lift={...state,action:'adjust',target:'waist',fitDelta:[32,0],fitHand:'both'};
  controls.prepare(lift,'Short',.28);
  assert.deepEqual(contact15.intent,{L:0,R:0});
  controls.prepare(lift,'Short',.75);
  assert.deepEqual(contact15.intent,{L:1,R:1});
  controls.prepare({...lift,phoneHeld:true},'Short',.77);
  assert.deepEqual(contact15.intent,{L:null,R:null});
  controls.prepare({action:'wait'},'Pink',0);
  assert.equal(weave.tension,1);
});

test('measure solved cloth in each moving body frame, including mirrored strap drift',()=>{
  const {controls,fit,root,chest,left,right}=fixture();
  assert.equal(controls.fit(),null);
  const before=fit(-29,18);
  assert.equal(before.held,false);
  assert.deepEqual(before.offsets,{waist:[-29,0],left_strap:[-29,18],right_strap:[0,18]});
  root.rotation.set(.7,-1.3,-.6);
  root.position.set(.5,.9,2);
  chest.rotation.set(.22,-.34,.43);
  assert.deepEqual(fit(-29,18),before);
  assert.deepEqual(fit(12,-7).offsets.left_strap,[12,-7]);
  right.o.visible=false;
  left.freeWorld[1]=NaN;
  controls.finish({},0,.05);
  assert.deepEqual(controls.fit().offsets,{waist:[12,0]});
  controls.stepTime(0,true);
  for(let i=0;i<6;i++){
    controls.stepTime(2.2,false);
    assert.equal(fit(),null);
  }
  assert.ok(fit());
  controls.prepare({action:'change',outfit:'Pink',target:'Swim',phoneHeld:true},'Swim',.7);
  assert.equal(controls.fit(),null);
  controls.prepare({action:'wait'},'Swim',0);
  controls.finish({},0,.05);
  assert.equal(controls.fit(),null);
});

test('a small pull changes the free hand with no direct writes to the simulated seam',()=>{
  const {controls,fit,joints,contact15,left}=fixture();
  fit(-24,28);
  const state={action:'adjust',actionId:1,target:'left_strap',phoneHeld:true,fitHand:'R',fitDelta:[14,-19]};
  const original=left.freeWorld.slice();
  controls.prepare(state,'Pink',.33);
  assert.deepEqual(contact15.intent,{L:null,R:0});
  assert.deepEqual(joints.digitEdits.IndexL,[0,0,0,0]);
  assert.ok(joints.digitEdits.IndexR[1]>30);
  assert.equal(joints.UpperArmL.quaternion.w,1);
  const hand=()=>joints.HandR.getWorldPosition(new T.Vector3());
  const start=hand();
  controls.prepare(state,'Pink',.65);
  assert.deepEqual(contact15.intent,{L:null,R:1});
  const travel=hand().sub(start);
  assert.ok(Math.abs(travel.x+.019)<.001&&Math.abs(travel.y-.014)<.001);
  assert.deepEqual(left.freeWorld,original);
  controls.prepare(state,'Pink',.81);
  assert.deepEqual(contact15.intent,{L:null,R:null});
  assert.equal(joints.digitEdits.IndexR[1],0);
});

test('a viewer grip cancels the current automatic reach even after releasing',()=>{
  const {controls,fit,contact15}=fixture();
  fit(-18,24);
  const state={action:'adjust',actionId:1,target:'waist',phoneHeld:true,fitHand:'R',fitDelta:[14,0]};
  const command={phase:'start',id:1,x:0,y:0};
  const camera=new T.PerspectiveCamera(45,1,.01,10);
  camera.position.z=1;
  controls.prepare(state,'Pink',.31);
  assert.equal(contact15.intent.R,0);
  assert.ok(controls.input(command,camera,[]));
  assert.equal(controls.fit().held,true);
  controls.prepare(state,'Pink',.4);
  assert.equal(contact15.intent.R,null);
  controls.input({...command,phase:'end'});
  assert.equal(controls.fit().held,false);
  controls.prepare(state,'Pink',.5);
  assert.equal(contact15.intent.R,null);
  controls.prepare({...state,actionId:2,fitHand:'L'},'Pink',.5);
  assert.deepEqual(contact15.intent,{L:null,R:null});
  controls.prepare({...state,actionId:3},'Pink',.5);
  assert.ok(contact15.intent.R>0);
});

test('an independent reach preserves locomotion, gaze and the occupied arm across actions',()=>{
  const {controls,fit,joints,contact15,waist}=fixture();
  fit(-26,8);
  const motion={id:'tug',target:'waist',fitHand:'R',fitDelta:[22,0],progress:.33};
  const walk={outfit:'Pink',action:'walk',target:'bed',progress:.85,actionId:'move',
    phoneHeld:true,fitMotion:motion};
  const foreground=['Head','Chest','Pelvis','UpperArmL','ForearmL','HandL'];
  const rotations=foreground.map(name=>joints[name].quaternion.setFromEuler(new T.Euler(.2,.1,.3)).clone());
  const vertices=waist.freeWorld.slice();
  controls.prepare(walk,'Pink',walk.progress);
  assert.deepEqual(contact15.intent,{L:null,R:0});
  assert.ok(joints.digitEdits.IndexR[1]>30);
  assert.ok(joints.UpperArmR.quaternion.w<1);
  assert.ok(foreground.every((name,i)=>joints[name].quaternion.equals(rotations[i])));
  assert.deepEqual(waist.freeWorld,vertices);
  contact15.holds={R:{id:'tops'},L:{id:'pants'}};
  controls.finish(walk,walk.progress,.05);
  assert.equal(controls.fit().gripped,false);
  const next={...walk,action:'look',actionId:'look-around',target:'rug',progress:.03,
    fitMotion:{...motion,progress:.64}};
  controls.prepare(next,'Pink',next.progress);
  assert.deepEqual(contact15.intent,{L:null,R:1});
  contact15.holds={R:{id:'pants'}};
  controls.finish(next,next.progress,.05);
  assert.equal(controls.fit().gripped,true);
  const released={...next,fitMotion:{...motion,progress:1}};
  controls.prepare(released,'Pink',released.progress);
  contact15.holds={};
  controls.finish(released,released.progress,.05);
  assert.deepEqual(contact15.intent,{L:null,R:null});
  assert.equal(controls.fit().fitMotionId,'tug');
  assert.equal(controls.fit().gripped,true);
  controls.prepare({...released,fitMotion:null},'Pink',.1);
  assert.equal(controls.fit().fitMotionId,undefined);
  assert.equal(controls.fit().gripped,undefined);
});

test('the overlay never crouches mid-step or overrides an object or viewer grip',()=>{
  const {controls,fit,joints,contact15}=fixture();
  fit(-27,21);
  const motion={id:'reach',target:'left_strap',fitHand:'R',fitDelta:[20,-15],progress:.5};
  const state={action:'dance',actionId:'dance',target:'Dance',outfit:'Pink',fitMotion:motion};
  controls.prepare({...state,grip:{id:'phone'}},'Pink',.15);
  assert.equal(joints.UpperArmR.quaternion.w,1);
  controls.prepare(state,'Pink',.25);
  assert.deepEqual(contact15.intent,{L:null,R:null});
  const update=id=>({...state,fitMotion:{...motion,id}});
  controls.prepare(update('next'),'Pink',.3);
  assert.ok(contact15.intent.R>0);
  const camera=new T.PerspectiveCamera(45,1,.01,10);
  camera.position.z=1;
  assert.ok(controls.input({phase:'start',id:1,x:0,y:0},camera,[]));
  controls.input({id:1,phase:'end'});
  controls.prepare(update('next'),'Pink',.4);
  assert.deepEqual(contact15.intent,{L:null,R:null});
  assert.equal(controls.fit().gripped,false);
  controls.prepare({action:'walk',fitMotion:{...motion,id:'cuff',target:'right_trouser_cuff'}},'Pink',.45);
  assert.deepEqual(contact15.intent,{L:null,R:null});
});

test('either strap can be approached with the wrist outside and the fingers facing in',()=>{
  for(const [side,hand] of [['left','R'],['right','L']]){
    const {controls,fit,joints,chest}=fixture();
    fit(-24,28);
    controls.prepare({action:'adjust',actionId:1,target:side+'_strap'},'Pink',.33);
    const wrist=joints['Hand'+hand].getWorldPosition(new T.Vector3());
    assert.ok(chest.worldToLocal(wrist).z>.075,'wrist clears the front of the strap by 25 mm');
  }
});
