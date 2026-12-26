import {test} from 'node:test';
import assert from 'node:assert/strict';
import * as T from 'three';
import {Sheet, initialSheet, box, capsule, H, COLS,ROWS,quant,vectors,collisionShapes,garmentSurface} from '../web/room_fabric.js';
import {buildBedroom} from '../web/bedroom.js';
import {buildBody} from '../web/body.js';
import catalog from '../web/objects.json' with {type:'json'};
const V=(...x)=>new T.Vector3(...x);
const ctx=new Proxy({createLinearGradient:()=>({addColorStop(){}}),createRadialGradient:()=>({addColorStop(){}})},{get:(o,k)=>o[k]||(()=>{})});
globalThis.document={createElement:()=>({getContext:()=>ctx})};
test('fast crossing cannot tunnel through the mattress or a clothed limb; tangential pull remains',()=>{
 const collider=box('mattress',[0,.4,0],[1,.22,1]);
 const p=V(.31,.02,.17);assert.ok(collider.project(p,V(0,.78,.17)));assert.ok(p.y>.51);assert.equal(p.x,.31);
 const arm=capsule('resident',V(-.4,.65,0),V(.4,.65,0),.072);
 const pt=V(.21,.25,0);assert.ok(arm.project(pt,V(.1,1.1,0)));assert.ok(pt.y>.72);
 const inside=V(.21,.62,0);assert.ok(arm.project(inside,V(.1,1.02,0)));assert.ok(inside.y>.72);
 const corner=V(.49,.44,.3);assert.ok(collider.project(corner,V(.60,1.12,.1)));assert.ok(Math.abs(corner.x-.49)<1e-6&&corner.y>.51);
 const side=V(.49,.44,.3);assert.ok(collider.project(side,V(.8,1.12,.1)));assert.ok(side.x>.509-.00001&&Math.abs(side.y-.44)<1e-6);
});
test('a raised garment fold supports the quilt above the underlying body, but never draws an underneath quilt through her',()=>{
 const shell=garmentSurface(add=>{add(.04,.85,0);add(.05,.84,.012);});
 const dropped=V(.043,.82,0);assert.ok(shell.project(dropped,V(.043,.91,0)));assert.ok(dropped.y>.85);
 const underneath=V(.043,.62,0);assert.equal(shell.project(underneath,V(.043,.63,0)),false);
});
test('arbitrary off-grid grip, contact, natural drape, exit disturbance and a second independent pull',()=>{
 const sheet=new Sheet(),bed=collisionShapes(catalog,{}),uv=[.49,.43],free=sheet.at([.02,.18]),start=sheet.at(uv),lift=start.clone().add(V(0,.68,0));
 assert.equal(sheet.grab(uv,start.clone().add(V(1,0,0))),false);assert.ok(sheet.grab(uv,start));
 for(let i=0;i<55;i++)sheet.step(bed,start.clone().lerp(lift,(i+1)/55));
 assert.ok(sheet.at(uv).distanceTo(lift)<.055);assert.ok(sheet.at([.02,.18]).distanceTo(free)<.48);
 // Resident slides under the lifted quilt rather than teleporting a collider
 // into a closed sheet. No cloth vertices are initialized over the resident.
 const torso=z=>capsule('resident',V(-1.95,.724,z-.24),V(-1.95,.724,z+.24),.146);
 for(let i=0;i<80;i++)sheet.step([...bed,torso(-2.55+1.43*(i+1)/80)],lift);
 sheet.grip=null;for(let i=0;i<90;i++)sheet.step([...bed,torso(-1.12)],null);
 assert.ok(sheet.contacts.resident?.size>0,'natural contact after release');
 const top=sheet.p.filter(p=>Math.abs(p.x+1.95)<.09&&p.z>-1.4&&p.z<-.79).map(p=>p.y);
 assert.ok(Math.max(...top)>.862,'quilt supported over the resident');
 const draped=sheet.p.map(p=>p.clone());for(let i=0;i<100;i++)sheet.step(bed,null);
 assert.ok(sheet.p.some((p,i)=>p.distanceTo(draped[i])>.07),'falls after occupant leaves');
 assert.ok(sheet.p.some((p,i)=>p.distanceTo(initialSheet()[i])>.14),'stays disturbed, not reset to a made-bed pose');
 const ref=new Sheet();for(let i=0;i<120;i++)ref.step(bed,null);
 const error=()=>sheet.p.map((p,i)=>p.distanceTo(ref.p[i])),rms=()=>Math.sqrt(error().reduce((a,n)=>a+n*n,0)/sheet.p.length),prior=rms();
 for(let j=0;j<3;j++){
   const d=error(),i=d.indexOf(Math.max(...d)),uv=[(i%COLS)/(COLS-1),Math.floor(i/COLS)/(ROWS-1)],a=sheet.at(uv),g=ref.at(uv),lift=g.clone().add(V(0,.08,0));
   assert.ok(sheet.grab(uv,a));
   for(let n=0;n<40;n++)sheet.step(bed,a.clone().lerp(lift,(n+1)/40));
   for(let n=0;n<34;n++)sheet.step(bed,lift.clone().lerp(g,(n+1)/34));
   sheet.grip=null;for(let n=0;n<50;n++)sheet.step(bed,null);
 }
 assert.ok(rms()<prior*.94,'independent manual pulls should materially straighten the made surface');
 assert.ok(sheet.p.every(p=>p.y>0&&Number.isFinite(p.x+p.y+p.z)));
 console.log('drape metrics',JSON.stringify({measuredOverbodyCrest:Math.max(...top),disturbedRms:prior,afterStraighteningRms:rms(),nodes:COLS*ROWS}));
});

test('real study desk and its movable top provide only actual support; cloth can fall through the open leg space',()=>{
 const run=(height)=>{
   const room=buildBedroom(new T.Scene(),{domElement:{dataset:{lite:'1'}},shadowMap:{}});
   try{
    const center=catalog.study_desk.center,points=initialSheet().map(p=>V(p.x+1.88+center[0],height,p.z+.867+center[2]));
    const saved={positions:quant(points),previous:quant(points),revision:'geometry',seq:0,operationId:''};
    const s={x:2.1,z:-2,outfit:'Pink',room:{},roomRevision:'geometry',action:'wait',progress:0,clock:0,silk:true,quiltSurface:saved,objects:{}};
    let touched=0;
    for(let t=0;t<65;t++){room.update(s,{wall:t*H},null,true);touched=Math.max(touched,room.quiltPhysics.state()?.contacts.study_desk?.size||0);}
    const sample=()=>room.quiltPhysics.state().p.filter(p=>Math.abs(p.x-center[0])<.37&&Math.abs(p.z-center[2])<.16).map(p=>p.y);
    const mid=sample();assert.ok(mid.length);
    const result={min:Math.min(...mid),max:Math.max(...mid),touched};
    if(height>1){
      for(let t=65;t<180;t++)room.update(s,{wall:t*H},null,true);
      s.objects.study_desk=[center[0]+1.8,center[1],center[2],0];
      // The change can arrive between fixed steps. Subsequent ticks should
      // notice the lost real support and let gravity act, not leave it frozen.
      room.update(s,{wall:179.1*H},null,true);
      for(let t=180;t<235;t++)room.update(s,{wall:t*H},null,true);
      result.afterRemovalMax=Math.max(...sample());assert.ok(result.afterRemovalMax<.45,JSON.stringify(result));
    }
    return result;
   }finally{room.dispose();}
 };
 const above=run(1.03),below=run(.31);
 assert.ok(above.touched>0&&above.max>.735,JSON.stringify(above));
 assert.ok(below.min<.04&&below.max<.65,JSON.stringify(below));
 console.log('real desk support',JSON.stringify({above,below}));
});

test('actual bedroom/rig stage and offline capture replay use the same measured material, colour and fringes',()=>{
 const scene=new T.Scene(),room=buildBedroom(scene,{domElement:{dataset:{lite:'1'}},shadowMap:{}}),body=buildBody(scene,{preview:true});
 try{
 const s={x:-.70,z:-.95,posture:'lying',yaw:Math.PI/2,outfit:'Pink',room:{},roomRevision:'fixture',action:'wait',progress:0,clock:0,silk:true};
 body.update(s,0);const pts=body.fabricBody();assert.ok(pts.joints.FootL&&pts.joints.Pelvis&&pts.joints.Neck);
 const mesh=[];room.object('quilt').traverse(o=>{if(o.isMesh)mesh.push(o);});
 const before=mesh.map(m=>m.geometry.attributes.position.array.slice()),colors=mesh.map(m=>m.geometry.attributes.color.array.slice());
 for(let t=0;t<64;t++){body.update(s,t*H);room.update(s,{wall:t*H},body.fabricBody,true);}
 const pkt=room.quiltPhysics.read();assert.ok(pkt?.positions?.length===COLS*ROWS*3);
 assert.ok(mesh.some((m,j)=>m.geometry.attributes.position.array.some((v,i)=>Math.abs(v-before[j][i])>.05)));
 mesh.forEach((m,i)=>assert.deepEqual(m.geometry.attributes.color.array,colors[i]));
 const a=mesh[0].geometry.attributes.position.array.slice();
 room.update({...s,quiltSurface:pkt},0);const b=mesh[0].geometry.attributes.position.array;
 const maxErr=Math.max(...a.map((v,i)=>Math.abs(v-b[i])));assert.ok(maxErr<.06,'same sampled shape in replay, difference '+maxErr);
 room.update({...s,quiltSurface:undefined},0);mesh.forEach((m,i)=>assert.deepEqual(m.geometry.attributes.position.array,before[i]));
 console.log('mesh',JSON.stringify({meshes:mesh.length,triangles:mesh.reduce((n,o)=>n+o.geometry.attributes.position.count/3,0),contact:pkt.contacts,quantizedReplayMax:maxErr}));
 }finally{room.dispose();}
});
