// Same continuous folded KES twill sheet and changing grip as textile_folded.mjs.
import {V,panel,pack} from '../web/textile_mesh.js';
import {PRESETS} from '../web/textile_presets.js';
import {H} from '../web/room_fabric.js';
import {stepCloth,textileReading} from '../web/textile_physics.js';
const frames=Number(process.argv[2]??6),direct=process.argv[3]==='direct',pitch=1/64,material=PRESETS.kes_twill;
const m=panel({id:'fold',material,width:33*pitch,length:16*pitch,pitch,center:[0,0,0]});
for(const [i,[u,v]] of m.uv.entries()){
 const top=u>=17*pitch;
 m.p[i].set((top?33*pitch-u:u)-8*pitch,material.thickness/2+(top?pitch:0),v-8*pitch);
 m.prev[i].copy(m.p[i]);
}
m.contactNodes={};
const asset={meshes:[pack(m)],seams:[]},inputs=[],baseline=[];
for(let i=0;i<frames;i++){
 const grips=i<frames/2?[{id:m.id,uv:[33*pitch,8*pitch],capacityN:1,goal:[-8*pitch,material.thickness/2+pitch+.003*(i+1),0]}]:[];
 const input={bodyFrame:'fold-body-'+(i+1),dt:H,handles:grips,...(i===0?{shapes:[]}: {})};inputs.push(input);
 if(direct){
  const t=performance.now(),r=stepCloth([m],[],[],grips.map(g=>({...g,goal:V(...g.goal)})),{dt:H});
  if(!r.checked||r.rejected)throw Error('Reference physical step rejected');
  baseline.push({geometry:Buffer.from(new Float64Array(m.p.flatMap(v=>v.toArray())).buffer).toString('base64'),reading:textileReading(m),report:r,computeMs:performance.now()-t});
 }
}
console.log(JSON.stringify({asset,inputs,baseline,vertices:m.p.length,faces:m.faces.length,dt:H}));
