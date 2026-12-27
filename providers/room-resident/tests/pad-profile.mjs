// Offline only. Measure the enrolled digit editor and contact15 probes in
// the wrist frame. Never fit to a screenshot or edit the enrolled bundle.
import {loadRig} from '../train_movement.mjs';
import {fitResidentHands} from '../web/articulation.js';
import {Quaternion,Vector3} from 'three';
process.on('uncaughtException',e=>{console.error(e.name,e.message);for(const line of (e.stack||'').split('\n').slice(1,8))console.error(line.replace(/data:text\/javascript;base64,[A-Za-z0-9+/=]+/g,'<rig>'));process.exit(1)});
const {gltf:{scene},physics,kit}=await loadRig(process.env.PORTRAIT_PACK);
const sim=new kit.Mechanics(scene,kit.parts(scene),physics);
const editor=new kit.Editor(sim,new kit.JointPose(sim));
const scale=kit.roomHandFitProfile?.schema===1?fitResidentHands(sim,kit.roomHandFitProfile.scale)[0]?.factor??1:1;
const axes=key=>kit.segments.find(s=>s.key===key).axes;
const bounds=[...axes('IndexL'),...axes('ThumbL')];
console.log(JSON.stringify({bounds,scale}));
const rest=Object.values(sim.joints).map(j=>[j,j.position.clone(),j.quaternion.clone()]);
const whole=new Set(kit.whole);
for(const it of sim.list)it.o.visible=whole.has(it.k);
const round=v=>Math.round(v*1000)/1000;
function measure(angles,side='L'){
 for(const [j,p,q] of rest){j.position.copy(p);j.quaternion.copy(q);}
 const [a,b,c,f,d,e]=angles;
 Object.assign(editor.values['Index'+side],[a,b,c,f]);
 Object.assign(editor.values['Thumb'+side],[d,e]);
 editor.apply();sim.contact=false;sim.pose(1/30,true,false);sim.contact=true;
 sim.integrate(1/30,true);sim.handFrame=540;sim.deform(true,false);
 const h=sim.contact15.hands[side],wrist=sim.joints['Hand'+side];
 const origin=wrist.getWorldPosition(new Vector3());
 const inv=wrist.getWorldQuaternion(new Quaternion()).invert();
 const local=v=>v.clone().multiplyScalar(.0024).sub(origin).applyQuaternion(inv).multiplyScalar(1000/scale).toArray().map(round);
 const tip=v=>h.probes.filter(p=>p.tip).sort((a,b)=>v.distanceToSquared(a.p)-v.distanceToSquared(b.p))[0];
 const t=tip(h.thumb),i=tip(h.index);
 if(!t||!i||t===i)throw Error('Need two distinct native contact probes');
 const gap=h.index.distanceTo(h.thumb)*2.4/scale;
 return {angles,index:local(h.index),thumb:local(h.thumb),gap:round(gap),thumbR:round(2.4*t.r/scale),indexR:round(2.4*i.r/scale),depth:round((t.r+i.r)*2.4/scale-gap)};
}
const samples=[
 [31,53,24,0,32,17],
 [27,55,27,0,34,24],
 [25,57,29,0,36,28],
 [22,60,31,0,38,32],
 [20,61,31,0,40,36]
];
for(const side of ['L','R'])for(const angles of samples){
 const limits=[...axes('Index'+side),...axes('Thumb'+side)];
 if(angles.some((x,i)=>x>limits[i][1]||x<limits[i][2]))throw Error('Outside enrolled digit limits');
 const sample=measure(angles,side),{thumb,index}=sample;
 const projected=round(Math.hypot(thumb[0]-index[0],thumb[1]-index[1]));
 console.log(JSON.stringify({side,...sample,projected}));
}
