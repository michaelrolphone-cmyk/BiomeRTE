import fs from 'node:fs';import assert from 'node:assert/strict';
import {Scene} from 'three';import {buildBedroom} from '../web/bedroom.js';
import {Sheet,saveDynamics,quant,H} from '../web/room_fabric.js';
import {Workshop} from '../web/textile_shop.js';
const state=JSON.parse(fs.readFileSync(0,'utf8'));
const context=new Proxy({},{get:()=>()=>({addColorStop(){}})});
globalThis.document={createElement:()=>({getContext:()=>context})};
const room=buildBedroom(new Scene(),{domElement:{dataset:{lite:'1'}},shadowMap:{}});
const q=new Sheet();for(const row of [q.p,q.prev])for(const v of row){v.x+=1.5;v.y+=1.0;v.z+=1.5;}q.mesh.refinement=0;q.mesh.refinementPhase=0;
state.quiltSurface={seq:0,revision:state.roomRevision,operationId:'',positions:quant(q.p),previous:quant(q.prev),dynamics:saveDynamics(q.mesh),materialClock:{attemptedSteps:0,acceptedSteps:0,acceptedAt:null}};
const checkpoints=[];
try{
 await room.updateAsync(state,{wall:0},null,true,()=>{});
 await room.updateAsync(state,{wall:3*H},null,true,async e=>{if(e?.checkpoint)checkpoints.push(e.checkpoint);});
 const end=room.quiltPhysics.pending();
 assert.ok(checkpoints.length>0,'None of the real material intervals was checkpointed '+JSON.stringify({clock:room.quiltPhysics.materialClock,mechanics:end?.mechanics}));
 assert.ok(end&&end.mechanics.accepted===true);
 console.log(JSON.stringify({checkpoints,end}));
}finally{room.dispose();}
