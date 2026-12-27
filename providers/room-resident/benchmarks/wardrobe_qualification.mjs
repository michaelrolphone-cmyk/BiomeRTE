// Run only where the enrolled model is available. Output contains
// aggregate errors and mechanical readings, never portrait coordinates.
// PORTRAIT_PACK=... node benchmarks/wardrobe_qualification.mjs 2 Pink Berry
import {Scene} from 'three';
import {loadRig} from '../train_movement.mjs';
import {buildBody} from '../web/body.js';
import {constraints} from '../web/textile_physics.js';
import {shellEnergy} from '../web/textile_shell.js';

const {gltf,physics,kit}=await loadRig(process.env.PORTRAIT_PACK);
const body=buildBody(new Scene());
let sim,clock=1;
class Observed extends kit.Mechanics{
  constructor(...args){super(...args);sim=this;}
}
await body.loadPortrait(gltf,physics,{...kit,Mechanics:Observed});
const frames=Number(process.argv[2]??2);
if(!Number.isSafeInteger(frames)||frames<1)throw RangeError('Frame count');
const presets=process.argv.slice(3);
const fits=new Map([
 ['oversize',['Pink',{whole:{Pink:1.2}}]],
 ['tight',['Sport',{whole:{Sport:.88},bodyAnchoring:false}]],
 ['long',['OrchidCropJeans',{topAxes:{OrchidCropJeans:{length:2}},bodyAnchoring:false}]],
 ['layered',['Custom~OrchidCropJeans~CourtTennisSkirt',{topAxes:{OrchidCropJeans:{length:2}},bottom:{CourtTennisSkirt:.8},bodyAnchoring:false}]]
]);
for(const name of presets.length?presets:['Pink','Blush','Swim','Berry','Sport','Short','Studio','CourtTennisSkirt','Ivory','Stripe',...fits.keys()]){
  const [outfit,wardrobeFitScales]=fits.get(name)??[name,{}];
  for(let i=0;i<frames;i++){
    const start=performance.now();
    try{
      await body.update({silk:true,outfit,action:'wait',posture:'standing',wardrobeFitScales},clock+=1/30);
      const elapsedMs=performance.now()-start,solver=sim.wardrobeTextiles;
      if(solver?.report?.rejected){
        console.log(JSON.stringify({name,i,elapsedMs,profile:solver.profile,rejected:solver.report}));
        process.exitCode=1;break;
      }
      const rows=solver?.articles.map(({m})=>{
        const shell=constraints(m);
        return {id:m.id,faces:m.faces.length,nodes:m.p.length,peakExtension:m.tension,
          zeroInverseMass:shell.inv.filter(w=>w===0).length,imposedSkinDisplacementM:m.skinCorrection,
          ...shellEnergy(shell,m.stepSeconds),contacts:Object.keys(m.contacts)};
      });
      const visible=sim.list.filter(a=>a.cloth&&a.o.visible);
      const invalid=visible.filter(a=>!a.o.geometry.attributes.position.array.every(Number.isFinite)).length;
      const {retries,substeps,iterationRetries,unresolvedJ}=solver?.report??{};
      console.log(JSON.stringify({name,i,elapsedMs,visible:visible.length,invalid,profile:solver?.profile,
        substeps,retries,iterationRetries,unresolvedJ,rows}));
      if(invalid)process.exitCode=1;
    }catch(error){
      console.log(JSON.stringify({name,i,error:error.message,detail:error.detail,elapsedMs:performance.now()-start}));
      process.exitCode=1;
      break;
    }
  }
}
