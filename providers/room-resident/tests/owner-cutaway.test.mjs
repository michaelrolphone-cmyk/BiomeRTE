import test from 'node:test';
import assert from 'node:assert/strict';
import * as T from 'three';
import {observerCutawayMask,withObserverCutaway,observerCutaway} from '../web/view_capture.js';
import {inventory} from '../web/film.js';
function fixture(){
 const scene=new T.Scene(),roomRoot=new T.Group(),root=new T.Group(),eyes=new T.Object3D(),phone=new T.Group();scene.add(roomRoot,root);root.add(eyes,phone);eyes.position.set(0,1.6,0);
 const points={Head:[0,1.65,0],Neck:[0,1.35,0],Spine:[0,1,0],Pelvis:[0,.7,0],UpperArmL:[.33,1.3,0],ForearmL:[.51,1,0],HandL:[.65,.75,0],UpperArmR:[-.33,1.3,0],ThighL:[.16,.7,0],ShinL:[.18,.25,0],FootL:[.18,.06,0]};
 const body={root,eyes,phone,posePoints:()=>points};
 const camera=new T.PerspectiveCamera(48,1,.025,20);camera.position.set(0,1.2,3);camera.lookAt(0,1,0);camera.updateMatrixWorld();
 function box(name,pos,scale,tag={},side=T.FrontSide,parent=roomRoot){
  const group=new T.Group();group.name=name;Object.assign(group.userData,tag);parent.add(group);
  const mesh=new T.Mesh(new T.BoxGeometry(...scale),new T.MeshBasicMaterial({side}));mesh.position.set(...pos);group.add(mesh);return {group,mesh};
 }
 return {scene,roomRoot,root,body,camera,box};
}
test('same owner mask clears off-axis vanity obstruction and a camera-inside solid, not background or fabric',()=>{
 const {scene,roomRoot,body,camera,box}=fixture();
 const off=box('Vanity bottle',[.32,1.17,1.45],[.14,.18,.18],{roomObject:'bottle'});
 const background=box('Far furniture',[0,1,-1],[2,3,.3],{roomObject:'wardrobe'});
 const side=box('Offscreen furniture',[-2,1,1],[.2,.2,.2],{roomObject:'other'});
 const fabric=box('Held fabric',[0,1.3,1.48],[.1,.2,.02],{roomFabric:true,roomObject:'quilt'});
 const hidden=box('Already hidden',[0,1.2,2],[.1,.1,.1],{roomObject:'hidden'});hidden.group.visible=false;
 const inside=box('Camera inside wall',[0,1.2,3],[.4,.4,.4],{observerStructure:true},T.DoubleSide);
 scene.updateMatrixWorld(true);
 const mask=observerCutawayMask(roomRoot,body,camera);
 assert.ok(mask.includes(off.group),'off-axis hand obstruction');
 assert.ok(mask.includes(inside.group),'surrounding rendered solid');
 assert.ok(!mask.includes(background.group));assert.ok(!mask.includes(side.group));assert.ok(!mask.includes(fabric.group));assert.ok(!mask.includes(hidden.group));
 const initial=inventory(scene,body,{root:roomRoot}).parts.map(p=>p.mesh);
 const draw=withObserverCutaway(mask,()=>inventory(scene,body,{root:roomRoot}).parts.map(p=>p.mesh));
 assert.ok(initial.includes(off.mesh));assert.ok(!draw.includes(off.mesh));assert.ok(!draw.includes(inside.mesh));assert.ok(draw.includes(background.mesh));assert.ok(draw.includes(fabric.mesh));
 assert.deepEqual(inventory(scene,body,{root:roomRoot}).parts.map(p=>p.mesh),initial);
 assert.throws(()=>observerCutaway(roomRoot,body,camera,()=>{throw Error('draw failure')}),/draw failure/);
 assert.equal(off.group.visible,true);assert.equal(inside.group.visible,true);assert.equal(hidden.group.visible,false);
});
test('unobstructed angle leaves legitimate scenery untouched',()=>{
 const {scene,roomRoot,body,camera,box}=fixture();
 const scenery=box('Table',[1.5,1,.5],[.3,.3,.3],{roomObject:'table'});const behind=box('Far wall',[0,1,-1.5],[4,3,.2],{observerStructure:true});scene.updateMatrixWorld(true);
 assert.deepEqual(observerCutawayMask(roomRoot,body,camera),[]);assert.equal(scenery.group.visible,true);assert.equal(behind.group.visible,true);
});
test('subject framing clears foreground prop in a gap without hiding off-frame or rear props',()=>{
 const {scene,roomRoot,body,camera,box}=fixture();
 const gap=box('Vanity foreground gap',[.11,1.12,1.5],[.055,.07,.08],{roomObject:'gap'});
 const outside=box('Legitimate side prop',[.85,1.12,1.5],[.055,.07,.08],{roomObject:'side'});
 const rear=box('Legitimate rear prop',[.12,1.1,-.3],[.055,.07,.08],{roomObject:'rear'});
 scene.updateMatrixWorld(true);
 const mask=observerCutawayMask(roomRoot,body,camera);
 assert.ok(mask.includes(gap.group));
 assert.ok(!mask.includes(outside.group));assert.ok(!mask.includes(rear.group));
});
