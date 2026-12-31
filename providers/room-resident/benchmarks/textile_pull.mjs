// Prescribed opposing pad targets, in-plane, in free space. These are
// constraint reactions and prescribed work, not enrolled tactile readings.
import {panel,V,mass} from '../web/textile_mesh.js';
import {responseAt,shellEnergy} from '../web/textile_shell.js';
import {constraints,stepCloth,binding} from '../web/textile_physics.js';
import {PRESETS} from '../web/textile_presets.js';
const material=PRESETS.jersey,capacityN=1,stiffnessNPerM=3000;
function pull(hz,pitch,passes,adaptive){
 const m=panel({id:'pull',width:.12,length:.08,center:[0,.2,0],material,pitch});
 const dt=1/hz,shell=constraints(m),startKg=mass(m);
 const handles=[-1,1].map(sign=>({id:m.id,side:sign<0?'left':'right',goal:V(.04*sign,.2,0),
   uv:[.06+.04*sign,.04],sign,capacityN,stiffnessNPerM}));
 const spring=h=>{
   const x=binding([m],h).p.distanceTo(h.goal),u=Math.min(x,capacityN/stiffnessNPerM);
   return stiffnessNPerM*u*(x-u/2);
 };
 const energy=()=>{
   const {membraneJ,bendingJ,kineticJ}=shellEnergy(shell,m.stepSeconds??dt);
   return membraneJ+bendingJ+kineticJ;
 };
 let work=0,residual=0,peakN=0,slip=0,steps=0,retries=0,peakStress=0,peakSpan=0,previous=0,positive=0;
 let grips=handles;
 const span=()=>binding([m],handles[0]).p.distanceTo(binding([m],handles[1]).p);
 for(let i=1;i<=hz*2/5;i++){
   const pulled=Math.min(i/(hz/5),1);
   let external=0;
   for(const h of grips){
     const before=spring(h);
     h.goal.x=h.sign*(.04+.003*pulled);
     external+=spring(h)-before;
   }
   // On release the prescribed spring is removed along with its stored work.
   if(i>hz/5){for(const h of grips)external-=spring(h);grips=[];}
   work+=external;
   const r=stepCloth([m],[],[],grips,{dt,passes,adaptive,gravity:0});
   steps+=r.substeps;retries+=r.retries;residual+=r.unresolvedJ;
   let held=0;
   for(const h of grips){held+=spring(h);peakN=Math.max(peakN,h.forceEstimateN);slip=Math.max(slip,h.slipM);}
   const stored=energy()+held;
   positive+=Math.max(0,stored-previous-external);previous=stored;
   // shellEnergy refreshes each element strain from the accepted geometry.
   let sum=0;
   for(const t of shell.tris)sum+=t.A*responseAt(shell.r,t.e,t.q).stress[0];
   peakStress=Math.max(peakStress,sum/(.12*.08));peakSpan=Math.max(peakSpan,span());
 }
 const state=shellEnergy(shell,m.stepSeconds);
 return {hz,pitch,passes,adaptive,vertices:m.p.length,steps,retries,peakN,peakSlipMm:slip*1000,
   peakMeanAxialNPerM:peakStress,peakSpanMm:peakSpan*1000,finalSpanMm:span()*1000,
   finalRmsSpeed:Math.sqrt(2*state.kineticJ/startKg),targetWorkJ:work,remainingJ:energy(),
   positiveOuterErrorJ:positive,positiveInternalErrorJ:adaptive?residual:null,massDeltaKg:mass(m)-startKg};
}
for(const pitch of [.04,.02,.01])for(const hz of [45,90,180])for(const passes of [6,12]){
 try{console.log(JSON.stringify(pull(hz,pitch,passes,process.argv.includes('--adaptive'))));}
 catch(error){
   if(!error.detail)throw error;
   console.log(JSON.stringify({hz,pitch,passes,rejected:error.message,...error.detail}));
 }
}
