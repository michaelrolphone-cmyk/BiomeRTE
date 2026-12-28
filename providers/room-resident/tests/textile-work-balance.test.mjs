
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {panel,pack} from '../web/textile_mesh.js';
import {PRESETS} from '../web/textile_presets.js';
import {stepCloth,constraints} from '../web/textile_physics.js';
import {shellEnergy} from '../web/textile_shell.js';

// A finite, moderate energy injection into an already suspended material
// must never be grandfathered merely because the starting energy is high.
// The callback represents an invalid contact proposal without measured work.
test('unexplained finite work cannot accumulate against stored energy',()=>{
 const m=panel({id:'energy',material:PRESETS.quilt,width:.1,length:.1,center:[0,50,0]});
 m.stepSeconds=1/45;constraints(m);
 const saved=structuredClone(pack(m)),before=shellEnergy(constraints(m),m.stepSeconds).totalJ;
 let trials=0;
 const inject=(meshes,h,from,to,stage)=>{
   if(stage.final){trials++;for(const mesh of meshes)for(let i=0;i<mesh.p.length;i++){
     mesh.p[i].y+=.12*h;mesh.prev[i].y+=.12*h;
   }}
   return {workBoundJ:0,feasible:true};
 };
 assert.throws(()=>stepCloth([m],[],[],[],{physicalContact:inject}),e=>{
   assert.equal(e.message,'Unresolved cloth energy');
   assert.ok(e.detail.gain>e.detail.workToleranceJ&&e.detail.workBoundJ===0);
   assert.ok(e.detail.gain<before,'Expected noncatastrophic finite work: '+JSON.stringify({before,detail:e.detail}));
   return true;
 });
 assert.ok(trials>0);
 assert.equal(JSON.stringify(pack(m)),JSON.stringify(saved),'rejection changes no accepted geometry, velocity, or history');
 const recovered=stepCloth([m],[],[],[]);
 assert.ok(recovered.checked&&recovered.netWorkResidualJ<=recovered.workToleranceJ);
 assert.ok(shellEnergy(constraints(m),m.stepSeconds).totalJ<=before+recovered.workToleranceJ);
});
