import {readFileSync} from 'node:fs';
import {Scene} from 'three';
import {buildBedroom} from '../web/bedroom.js';
import {Sheet,H,vectors,collisionShapes} from '../web/room_fabric.js';
import {PRESETS} from '../web/textile_presets.js';
import {sceneSolver} from '../web/textile_view.js';
const saved=JSON.parse(readFileSync(0,'utf8')),q=saved.quiltSurface;
if(q?.dynamics?.format!=='f64le-v1')throw Error('Actual accepted quilt required');
const ctx=new Proxy({},{get:()=>()=>({addColorStop(){}})});
globalThis.document={createElement:()=>({getContext:()=>ctx})};
const room=buildBedroom(new Scene(),{domElement:{dataset:{lite:'1'}},shadowMap:{}});
room.update({objects:saved.objects??{},outfit:'Pink',clock:0},0);
const joints={};for(const [hand,parts] of Object.entries(q.armGeometry??{}))for(const [key,id] of [['shoulder','UpperArm'],['elbow','Forearm'],['wrist','Hand']])if(parts[key])joints[id+(hand==='left'?'L':'R')]=parts[key];
const shapes=room.contactShapes({objects:saved.objects??{}}).concat(collisionShapes({}, {},joints));
for(const kind of ['passive','moving','grip']){
 const sheet=new Sheet(vectors(q.positions),vectors(q.previous),PRESETS.quilt,null,q.dynamics),uv=[.49,.43],at=sheet.at(uv);
 if(kind==='moving')for(const p of sheet.prev)p.y-=.12*sheet.mesh.stepSeconds;
 if(kind==='grip'&&!sheet.grab(uv,at))throw Error('Actual local grip binding unavailable');
 for(let i=0;i<6;i++){
  const hand=at.clone();hand.y+=.002*(i+1);
  const {mesh,handles}=sheet.prepare(shapes,hand),started=performance.now();
  const solve=sceneSolver({physicalAttention:{policy:{mode:'interactive',spacingM:.12,skinSpacingM:.035,passes:3}}});
  const result=solve([mesh],shapes,[],handles,{dt:H});sheet.finish(result);
  console.log(JSON.stringify({kind,interval:i,ms:performance.now()-started,quality:result.quality,checked:result.checked,endpoint:result.approximation?.endpoint,kineticJ:result.approximation?.retainedKineticJ,faces:mesh.faces.length,handles:handles.length}));
 }}
room.dispose();
