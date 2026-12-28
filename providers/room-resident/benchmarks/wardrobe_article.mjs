// Shared browser and Node fixture for the production wardrobe solver.
import {PRESETS} from '../web/textile_presets.js';
import {wardrobeSolver} from '../web/wardrobe_textiles.js';
import {constraints} from '../web/textile_physics.js';

export function article(width,rows){
 const buffer=new Float32Array(width*rows*3);
 for(let i=0;i<width*rows;i++){
   const t=i%width*2*Math.PI/width;
   buffer.set([.1*Math.sin(t)/.0024,(3.1-.012*Math.floor(i/width))/.0024,.1*Math.cos(t)/.0024],3*i);
 }
 const active={rest:buffer.slice(),meshes:[],constraint:[],seams:[]};
 const contact15={live:new Map(),clock:0,hands:{},holds:{},hitCount:0,reports:{},total:0};
 const weave={upper:{P:buffer,V:new Float32Array(buffer.length),step(){this.active=active;}},step(){throw Error('Second integrator');}};
 const kit=wardrobeSolver({contact15,weave,joints:{}},{projectParticle(){}});
 const config={identity:{top:'tube'},axes:{top:[1,1,1]},material:{top:PRESETS.jersey},
   topology:()=>({width,rows}),anchored:false};
 function prepare(){
   contact15.clock++;
   weave.step({list:[{id:'tube',cloth:true,o:{visible:true}}]},1/45);
   return [config,1/45,{clock:contact15.clock/45}];
 }
 function accepted(){
   const m=kit.articles[0].m;
   if(!kit.report.checked||kit.report.rejected)throw Error('Unchecked trajectory');
   return {pose:m.p,previous:m.prev,strain:constraints(m).tris.map(t=>t.q),step:m.stepSeconds,
     history:m.relaxedStrain,refinement:m.refinement,phase:m.refinementPhase,
     contact:m.contactEstimate,report:kit.report,visual:buffer};
 }
 return {kit,prepare,accepted,buffer};
}
