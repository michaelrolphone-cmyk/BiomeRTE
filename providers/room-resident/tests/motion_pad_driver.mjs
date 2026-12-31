// Mechanical fixture only. Measure two pads and a free panel with the actual
// Workshop solver. No resident, scene mutations or simulation fast paths.
import {Workshop} from '../web/textile_shop.js';
import {panel,pack} from '../web/textile_mesh.js';
import {box} from '../web/room_fabric.js';
import {measuredPadFeedback} from '../web/bedroom.js';
import assert from 'node:assert/strict';
import fs from 'node:fs';
const material={density:.16,warp:.92,weft:.83,shear:.49,bend:.064,thickness:.00052,
    friction:.48,damping:.032,roughness:.8,color:'#4860ac',pattern:'stripe',name:'cotton'};
const table=box('support',[0,-.025,0],[1,.05,1]);
const runs=JSON.parse(fs.readFileSync(0,'utf8'));
const output=[];
for(const {x,gap,offset=0,friction=.48,steps=12,thumbRadiusM=.016,indexRadiusM=.016} of runs){
  const id='cloth-1',uv=[.1,.1],goal=[x,.009,0];
  const cloth=panel({id,material:{...material,friction},width:.2,length:.2,center:goal,pitch:.05});
  const shop=new Workshop({epoch:'bench',seq:0,serial:1,pieces:[pack(cloth)],tools:[],holds:{},seams:[],events:[]});
  const rows=[];
  for(let i=0;i<steps;i++){
    const op=i?'carry':'take',p=x+offset+(indexRadiusM-thumbRadiusM)/2,d=Array.isArray(gap)?gap[i]:gap;
    const y=goal[1]+i*.0025;
    const pose={pads:{right:{thumbRadiusM,indexRadiusM,thumb:[p-d/2,y,0],index:[p+d/2,y,0]}},joints:{}};
    const cmd=i?null:{action:'take_textile',hand:'right',id,goal,uv};
    shop.step(pose,[table],cmd,1,op);
    const state={textiles:{epoch:'bench'},actionId:op};
    const pad=measuredPadFeedback(shop,state);
    assert.equal(measuredPadFeedback(shop,{...state,actionId:'stale'}),undefined);
    assert.equal(measuredPadFeedback(shop,{...state,textiles:{epoch:'wrong'}}),undefined);
    const q=shop.point({id,uv});
    rows.push({pad,position:q.toArray(),held:!!shop.holds.right,requestedGap:d});
  }
  output.push(rows);
}
console.log(JSON.stringify(output));
