// Controlled fixture for the existing skirt and posed-skin paths. It
// deliberately uses a moving tapered cylinder instead of an enrolled rig.
import * as T from 'three';
import {garmentBarrier,wardrobeFinish} from '../web/garments.js';
import catalog from '../web/objects.json' with {type:'json'};
const model=new T.Group(),Pelvis=new T.Group();Pelvis.position.y=.94;model.add(Pelvis);
const skin={o:new T.Mesh(new T.CylinderGeometry(.12,.11,.6,48,8).translate(0,.75,0)),k:'Surface'};
const positions=skin.o.geometry.attributes.position,n=positions.count;
const B=new Float32Array(n*12);
for(let i=0;i<n;i++)for(let j=0;j<3;j++)B[i*12+j]=positions.array[i*3+j]/.0024;
const geo=new T.CylinderGeometry(.134,.162,.25,72,12,true).translate(0,.837,0);
const panel={o:new T.Mesh(geo),k:'Lime',cloth:true,source:geo.attributes.position.array.slice()};
const sim={root:model,joints:{Pelvis},fabric:{B,base:[[skin,n]]},list:[skin,panel],contact15:{}};
const barrier=garmentBarrier(sim),finish=wardrobeFinish(model,[panel],sim.joints,sim),style=catalog.outfit_courttennisskirt;
const contact={project:barrier.projectParticle,resolve:barrier.openPanel,restore:barrier.restorePanel};
const started=performance.now(),records=[];
const original=style.look.bottomMechanics;
try{
 style.look.bottomMechanics='metric';
for(const [width,length,depth] of [[1,1,1],[1,2,1],[.5,2,.5],[2,.5,2],[1,1,1]]){
 const fit={bottomAxes:{CourtTennisSkirt:{width,length,depth}}};
 const result={fit:[width,length,depth],minVisible:1728,maxSeamGapM:0,maxRadialOverlapM:0,maxRadiusM:0};
 for(let step=0;step<10;step++){
   for(let i=0;i<n;i++)B[i*12]= (positions.getX(i)+.025*Math.sin(Math.PI*step/9))/.0024;
   barrier.prepare();
   finish(style.outfit,style.outfit,[],false,{wardrobeFitScales:fit},1/30,contact);
   const skirt=model.getObjectByName('Pleated overskirt'),p=skirt.geometry.attributes.position;
   if(!p.array.every(Number.isFinite))throw RangeError('Invalid skirt');
   result.minVisible=Math.min(result.minVisible,skirt.geometry.index.count/3);
   for(let i=0;i<p.count;i++){
     if(i%73===0){
       const a=new T.Vector3().fromBufferAttribute(p,i),b=new T.Vector3().fromBufferAttribute(p,i+72);
       result.maxSeamGapM=Math.max(result.maxSeamGapM,a.distanceTo(b));
     }
     const x=p.getX(i),y=p.getY(i),z=p.getZ(i);
     result.maxRadiusM=Math.max(result.maxRadiusM,Math.hypot(x,z));
     if(y<.45||y>1.05)continue;
     // Radial overlap against the ideal smooth test frustum, evaluated
     // at every original vertex, including any clipped from the draw.
     const radius=.11+(y-.45)*.01/.6;
     const d=Math.hypot(x-.025*Math.sin(Math.PI*step/9),z);
     result.maxRadialOverlapM=Math.max(result.maxRadialOverlapM,radius-d);
   }
 }
 records.push(result);
}
}finally{
 if(original===undefined)delete style.look.bottomMechanics;
 else style.look.bottomMechanics=original;
}
console.log(JSON.stringify({steps:50,elapsedMs:performance.now()-started,records}));
