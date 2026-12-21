import test from 'node:test';
import assert from 'node:assert/strict';
import {Group,Vector3} from 'three';
import {bindMandible,jawPose} from '../jaw_motion.js';

// Artificial pivot and distances exercise the transform independently of
// any resident's private arch, dimensions or mesh.
const profile={pivot:[3,8,2],angle:.3,slide:.7,excursion:1.2,yaw:.05,incisorZ:12,clearance:.3};
const rest={smileL:0,smileR:0,jawOpen:0,jawLeft:0,jawRight:0,lowerLip:0,tongueOut:0};
const drive=(v,blink,lip)=>({...rest,...v,jawOpen:Math.max(v.jawOpen??0,.33*lip)});
const part=name=>({m:{name,keys:[]},o:new Group()});
function setup(){
  const objects=['Upper teeth','Upper gum','Lower teeth','Lower gum','Tongue'].map(part);
  const head=new Group();
  head.add(...objects.map(o=>o.o));
  const face={objects,old:{morphTargetInfluences:[0,0]}};
  const move=bindMandible(face,profile,drive);
  return {head,face,move:v=>{move(v);head.updateMatrixWorld(true)},row:objects.map(o=>o.o)};
}
const close=(a,b)=>assert.ok(Math.abs(a-b)<1e-8,a+' != '+b);
test('Fixed upper arch, rigid lower crowns and gums, even during an asymmetric head turn',()=>{
  const {head,move,row:[top,gum,bottom,lower]}=setup();
  const a=new Vector3(1,3,12),b=new Vector3(5,4,9);
  move({});
  const fixed=top.matrix.clone(),center=a.clone().applyMatrix4(bottom.matrix);
  head.rotation.set(.7,-.4,.9);
  head.position.set(8,5,2);
  for(const shift of [-1,-.12,0,.65,1]){
    for(let i=0;i<=20;i++){
      move({jawOpen:i/20,jawLeft:Math.max(0,shift),jawRight:Math.max(0,-shift)});
      assert.ok(top.matrix.equals(fixed)&&gum.matrix.equals(fixed));
      assert.ok(bottom.matrixWorld.equals(lower.matrixWorld));
      const x=a.clone().applyMatrix4(bottom.matrixWorld),y=b.clone().applyMatrix4(bottom.matrixWorld);
      close(x.distanceTo(y),a.distanceTo(b));
      close(bottom.matrix.determinant(),1);
      if(i>0)assert.ok(a.clone().applyMatrix4(bottom.matrix).y<center.y);
    }
  }
});
test('Opening advances monotonically, side travel mirrors, and replay cannot accumulate drift',()=>{
  const {face,move,row:[,,jaw,,tongue]}=setup();
  for(const smile of [0,.4,.95])for(const lowerLip of [0,.5,1]){
    let before=-Infinity;
    for(let t=0;t<=100;t++){
      const p=jawPose(profile,{...rest,jawOpen:t/100,smileL:smile,smileR:smile,lowerLip});
      assert.ok(p.pitch>before);
      before=p.pitch;
    }
  }
  const front=new Vector3(3,5,12);
  const x=w=>{move(w);return front.clone().applyMatrix4(jaw.matrix).x};
  const side=x({jawRight:.8});
  assert.ok(side<3);close(side+x({jawLeft:.8}),6);
  const pose={jawOpen:.37,smileL:.9,smileR:.7,jawLeft:.6};
  move(pose);
  const target=jaw.matrix.clone();
  move({jawOpen:.94,tongueOut:1});
  assert.equal(tongue.position.length(),0);
  move(pose);
  assert.ok(jaw.matrix.equals(target));
  move({});
  assert.ok(!jaw.matrix.equals(target));
  face.old.morphTargetInfluences[1]=1;move({});
  assert.ok(jaw.rotation.x>0);
  face.old.morphTargetInfluences[1]=0;move({});
  close(jaw.position.length(),0);
});
test('The rigid path rejects a second set of lower arch blend shapes',()=>{
  const {face}=setup();
  face.objects[2].m.keys.push({k:'jawOpen'});
  assert.throws(()=>bindMandible(face,profile,drive),/rigid mandibular/);
});
