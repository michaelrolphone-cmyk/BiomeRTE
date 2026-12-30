import {readFileSync} from 'node:fs';
import {PRESETS} from '../web/textile_presets.js';
import {assemblePattern} from '../web/sewn-pattern.js';
import {decodePhysicalValue,installCheckpointMesh} from '../web/host_checkpoint.js';
import {interactiveResolution,updateAcceptedDense} from '../web/adaptive_garment.js';
import {constraints,stepCloth} from '../web/textile_physics.js';
import {interactiveSkin,interactiveContactReceipt} from '../web/physical_lod.js';
import {kinematicSurfaceProjector} from '../web/textile_kinematic_surface.js';
import {shellEnergy} from '../web/textile_shell.js';
import {softContacts,kinematicSurfaceContacts,projectCapsules} from '../web/textile_contact.js';
const {pattern}=decodePhysicalValue(JSON.parse(readFileSync(0,'utf8')));
const articles=[];
for(const e of pattern.entries){
 const row=e.adaptive?.fine?.mesh??e.physical;
 const dense=assemblePattern(e.draft,row.topology.id,PRESETS[e.material]);
 installCheckpointMesh(dense,row);
 const sites=new Set(Object.entries(dense.contactNodes??{}).filter(([k])=>/^hand|tool/i.test(k)).flatMap(([_,s])=>[...s]));
 const a={dense,m:dense,draft:e.draft,extra:new Map(),inv:constraints(dense).inv};
 const report={adaptive:[]};let ok=false,error;
 try{ok=interactiveResolution(a,Number(process.argv[2]),sites,report);}catch(e){error=e.name+':'+e.message;}
 console.log(JSON.stringify({slot:e.slot,original:dense.faces.length,physical:a.m.faces.length,ok,error,report:report.adaptive}));
 if(!ok)throw Error('actual floor reduction failed');articles.push(a);
}

const skin={id:'resident-surface',kinematicSurface:true,fixedSweptGeometry:true,sweepRevision:{},p:pattern.positions,prev:pattern.positions.map(p=>p.clone()),faces:pattern.skinOrder.topology.faces,material:PRESETS.wardrobe};
const started=performance.now(),proxy=interactiveSkin(skin,Number(process.argv[3]??.035));
console.log(JSON.stringify({skinFaces:skin.faces.length,proxyFaces:proxy.faces.length,skinPrepMs:performance.now()-started}));
const meshes=articles.map(a=>a.m),links=meshes.flatMap(m=>m.links);
const dt=1/45;
function energy(){return meshes.reduce((n,m)=>{const e=shellEnergy(constraints(m),m.stepSeconds??dt);return n+e.membraneJ+e.bendingJ+e.kineticJ+e.gravityJ;},0)}
const moving=process.argv[4]==='moving';
for(let i=0;i<(moving?8:16);i++){
 if(moving){for(const [k,v] of skin.p.entries()){skin.prev[k].copy(v);v.x+=.005;}skin.sweepRevision={};interactiveSkin(skin,Number(process.argv[3]??.035));}
 const before=energy(),start=performance.now();
 const report=stepCloth(meshes,[],links,[],{dt,passes:3,adaptive:false,interactive:true,physicalContact:kinematicSurfaceProjector(proxy,constraints),physicalContactEachSweep:true,interactiveEndpoint:()=>interactiveContactReceipt(meshes,proxy,[],dt,{constraints,kinematicSurfaceContacts,softContacts,projectCapsules},Number(process.argv[3]??.035))});
 for(const a of articles)updateAcceptedDense(a);
 const elapsedMs=performance.now()-start,after=energy();
 const contacts=kinematicSurfaceContacts(meshes,constraints,proxy,dt,{collectOnly:true}).witnesses;
 const self=softContacts(meshes,constraints,dt,null,{},null,true).witnesses;
 console.log(JSON.stringify({interval:i,elapsedMs,checked:report.checked,approximation:report.approximation,completedSubsteps:report.substeps,authoredWorkDiagnosticJ:after-before-report.workBoundJ,
    bodyPenetrationM:contacts.reduce((v,w)=>Math.max(v,w.depth),0),selfPenetrationM:self.reduce((v,w)=>Math.max(v,w.depth),0),energyBefore:before,energyAfter:after}));
}
