// Private enrolled probe. Input is a sequence of ordinary room samples
// produced by textiles.apply_sample. Emit contact metrics, never geometry.
import {readFileSync} from 'node:fs';
import {Scene} from 'three';
import {loadRig} from '../train_movement.mjs';
import {buildBody} from '../web/body.js';
import {H,padReading,pinchDepth} from '../web/room_fabric.js';
import {V} from '../web/textile_mesh.js';
import {textileController} from '../web/textile_view.js';
import {measureTactile} from '../web/body_tactile.js';
import {textileReading} from '../web/textile_physics.js';
import * as bedroom from '../web/bedroom.js';
process.on('uncaughtException',e=>{console.error(e.name,e.message);for(const line of (e.stack||'').split('\n').slice(1,8))console.error(line.replace(/data:text\/javascript;base64,[A-Za-z0-9+/=]+/g,'<rig>'));process.exit(1)});
const states=JSON.parse(readFileSync(0,'utf8'));
const {gltf,physics,kit}=await loadRig(process.env.PORTRAIT_PACK);
const scene=new Scene(),body=buildBody(scene),controller=textileController(scene,{},new Map());
let sim;
class Observed extends kit.Mechanics{constructor(...a){super(...a);sim=this;}}

for(const [i,state] of states.entries()){
 const wall=1+i*H;
 const start=performance.now();
 await body.update(state,wall);
 if(!i)await body.loadPortrait(gltf,physics,{...kit,Mechanics:Observed});
 const pose=body.fabricBody(),pads=padReading(pose.pads.right,true),cmd=state.textileOperation;
 const p=controller.shop?.point(cmd)??V(...cmd.start);
 controller.update(state,()=>pose,true,wall+(i?1e-9:0));
 const shop=controller.shop,obs=shop.observation,m=shop.piece(cmd.id),q=shop.point(cmd);
 if(shop.seq!==i+1)throw Error('Expected exactly one fixed material interval per pose');
 const accepted=obs.integration.accepted!==false;
 const feedback=bedroom.measuredPadFeedback?.(shop,state)?.readings?.right;
 const skin=measureTactile(sim,sim.joints,sim.root.parent,controller.layer);
 const tips=skin.contacts.filter(c=>c.hand==='right'&&c.surface===cmd.id&&c.tip);
 const physical=textileReading(m,obs.integration.accepted===false?obs.integration:undefined);
 const record={i,action:cmd.action,progress:state.progress,ms:Math.round(performance.now()-start),
   accepted,wardrobe:sim.wardrobeTextiles?.report?.rejected?'rejected':'unconfirmed',
   gap:pads.gap,err:pads.at.clone().sub(V(...state.grip.hands[0].center)).toArray(),depth:pinchDepth(pads,p,shop.gripRadius(cmd.id)),
   p:p.toArray(),q:q.toArray(),held:!!shop.holds.right,effect:shop.observation.effect,
   feedback,force:obs.touches?.right?.forceEstimateN,skin:skin.status,
   tips:tips.map(c=>[c.region,c.clearanceM]),contacts:physical.contacts,
   kineticJ:physical.kineticJ,slip:obs.touches?.right?.slipM,
   handleWorkJ:obs.integration.handleWorkJ,capsuleWorkJ:obs.integration.capsuleWorkJ,workBoundJ:obs.integration.workBoundJ,unresolvedJ:obs.integration.unresolvedJ,
   rejection:shop.observation.integration?.reason,last:shop.events.at(-1)?.kind};
 if(sim.wardrobeTextiles?.report?.checked&&!sim.wardrobeTextiles.report.rejected)record.wardrobe='checked';
 console.log(JSON.stringify(record));
}
