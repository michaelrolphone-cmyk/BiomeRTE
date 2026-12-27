import {immediate,resultOf} from './textile_async.js';
import * as T from 'three';
import {V,panel,cut,locate,blend,mass,pack,unpack,area} from './textile_mesh.js';
import {binding,stepCloth} from './textile_physics.js';
import {resolveMaterial} from './textile_presets.js';
import {box,capsule,fingerCapsules,armBarrier,padReading,pinchDepth,openedPinch,fastenerContact,H} from './room_fabric.js';

const up=V(0,1,0);
export const local=(t,x,y,z)=>V(x,y,z).applyAxisAngle(up,t.yaw).add(V(...t.p));
const ref=(m,f,w,p)=>({id:m.id,uv:[0,1].map(j=>w.reduce((a,k,i)=>a+k*m.uv[f[i]][j],0)),near:p.toArray()});
export function nearLayers(meshes,point,radius){
 const hits=[],q=V(),w=V();
 for(const m of meshes)for(const f of m.faces){
   const tri=new T.Triangle(...f.map(i=>m.p[i]));
   tri.closestPointToPoint(point,q);const d=q.distanceTo(point);
   if(d>radius||!tri.getBarycoord(q,w))continue;
   hits.push({...ref(m,f,w.toArray(),q),distance:d});
 }
 hits.sort((a,b)=>a.distance-b.distance);
 // Reject neighbours of the same patch but retain a fold of the same piece.
 return hits.filter((a,i)=>!hits.slice(0,i).some(b=>a.id===b.id&&Math.hypot(a.uv[0]-b.uv[0],a.uv[1]-b.uv[1])<2*radius));
}
export function toolShapes(t,prior=t){
 // Use actual shaft diameters and interpolate the previous tool pose
 // on adaptive retries. A box with the furniture margin turned the
 // needle into a 21 mm obstacle appearing inside the cloth each tick.
 const shaft=(a,b,r)=>capsule(t.id,local(t,a,0,0),local(t,b,0,0),r,
   local(prior,a,0,0),local(prior,b,0,0));
 const block=(x,y,z,w,h,d)=>box(t.id,local(t,x,y,z).toArray(),[w,h,d],t.yaw);
 switch(t.kind){
 case 'table':return [block(0,-.022,0,1.22,.044,.7),...[-.56,.56].flatMap(x=>[-.30,.30].map(z=>block(x,-.39,z,.04,.70,.04)))];
 case 'machine':return [block(.105,-.014,0,.36,.028,.19),block(.235,.105,0,.075,.21,.16),block(.112,.201,0,.314,.052,.115)];
 case 'scissors':return [shaft(-.05,.025,.007)];
 case 'needle':return [shaft(-.034,.034,.001)];
 default:return [block(0,0,0,...t.size)];
 }
}
// Carry the tool in its measured handle frame. Test the swept grip,
// shaft ends and extremities against the same level and body colliders
// that support a free tool. A resting support may be tangent at entry.
function toolBarrier(t,goal,yaw,shapes){
 const [w,h,d]=t.size??[0,0,0],bottom=t.bottom??h/2;
 const end={p:goal.toArray(),yaw},offsets=[[0,0,0],[0,-bottom,0]];
 for(const x of [-w/2,w/2]){
   offsets.push([x,0,0]);
   for(const z of [-d/2,d/2])for(const y of [-bottom,h-bottom])offsets.push([x,y,z]);
 }
 const q=V(),r=V(),swept=new T.Box3();
 for(const offset of offsets){
   const a=local(t,...offset),b=local(end,...offset);
   if(a.equals(b))continue;
   swept.setFromPoints([a,b]);
   for(const shape of shapes){
     if(shape.bounds&&!shape.bounds.intersectsBox(swept))continue;
     if(!shape.project(q.copy(b),a))continue;
     if(shape.project(r.copy(a),a)&&q.distanceTo(b)<=r.distanceTo(a)+1e-9)continue;
     return shape.id;
   }
 }
}
// Intersect the actual solved thread segment with the finite rectangle
// swept by the blade. Clip coplanar stitches along both blade dimensions.
function crossesBlade(start,end,depth,a,b){
 const axis=end.clone().sub(start),length=axis.length();
 if(length<1e-8||!a||!b)return false;
 axis.normalize();
 const normal=V().crossVectors(axis,up).normalize();
 if(!normal.lengthSq())return false;
 const height=V().crossVectors(normal,axis),base=a.clone().sub(start),delta=b.clone().sub(a);
 let lo=0,hi=1;
 for(const [dir,min,max] of [[normal,-1e-8,1e-8],[axis,0,length],[height,-depth,depth]]){
   const x=base.dot(dir),v=delta.dot(dir);
   if(Math.abs(v)<1e-14){if(x<min||x>max)return false;continue;}
   const t0=(min-x)/v,t1=(max-x)/v;
   lo=Math.max(lo,Math.min(t0,t1));hi=Math.min(hi,Math.max(t0,t1));
   if(hi<lo)return false;
 }
 return true;
}
export class Workshop{
 constructor(saved){
   this.epoch=saved.epoch;this.seq=saved.seq;this.serial=saved.serial;
   this.meshes=saved.pieces.map(m=>m.faces?unpack(m):{...structuredClone(m),...panel(m)});
   this.tools=structuredClone(saved.tools);this.seams=structuredClone(saved.seams);
   this.holds=structuredClone(saved.holds);this.events=structuredClone(saved.events);
   this.observation={};this.viewer=null;
 }
 id(prefix){return prefix+'-'+(++this.serial);}
 record(kind,data){this.events.push({kind,seq:this.seq,source:this.source,...data});this.events=this.events.slice(-48);}
 snapshot(){
   return structuredClone({epoch:this.epoch,seq:this.seq,serial:this.serial,pieces:this.meshes.map(m=>({...pack(m),mass:mass(m)})),
     tools:this.tools,seams:this.seams,holds:this.holds,events:this.events,observation:this.observation});
 }
 tool(id){return this.tools.find(t=>t.id===id);}
 piece(id){return this.meshes.find(m=>m.id===id);}
 assembly(id){
   // A clip is a tool, not part of the permanent construction.
   const members=new Set([id]);
   for(const key of members)for(const s of this.seams)if(s.kind==='stitch'){
     if(s.a.id===key)members.add(s.b.id);
     if(s.b.id===key)members.add(s.a.id);
   }
   return this.meshes.filter(m=>members.has(m.id));
 }
 point(r){const t=this.tool(r.id);return t?V(...t.p):binding(this.meshes,r)?.p;}
 gripRadius(id){
   const tool=this.tool(id);
   return tool?(tool.grip??tool.size[1]/2):this.piece(id)?.material.thickness/2;
 }
 // An owner reposition changes the coordinate frame of worn assemblies.
 // Apply the same rigid transform to BOTH samples, once per stitched
 // cluster, preserving momentum in that frame. Loose pieces stay in place.
 repositionWorn(a,b){
   const angle=(b.yaw??0)-(a.yaw??0);
   if(![a.x,a.z,b.x,b.z,angle].every(Number.isFinite)||a.x===b.x&&a.z===b.z&&!angle)return;
   const from=V(a.x,0,a.z),to=V(b.x,0,b.z),moved=new Set();
   for(const m of this.meshes)if(m.anchor&&m.fit?.anchoring!==false&&!moved.has(m)){
     for(const part of this.assembly(m.id)){
       for(const row of [part.p,part.prev])for(const p of row)p.sub(from).applyAxisAngle(up,angle).add(to);
       moved.add(part);
     }
   }
 }
 slice(start,end,depth){
   const before=this.meshes,updates=[],begin=this.profile&&performance.now();
   const severed=this.seams.filter(s=>s.kind==='stitch'&&crossesBlade(start,end,depth,this.point(s.a),this.point(s.b)));
   const remaining=this.seams.filter(s=>!severed.includes(s));
   const links=[...remaining.flatMap(s=>[s.a,s.b]),...Object.values(this.holds),this.viewer].filter(Boolean);
   const after=before.flatMap(m=>{
     const fragments=cut(m,start,end,up,depth,()=>this.id('cloth'));
     if(fragments[0]===m)return [m];
     for(const r of links.filter(r=>r.id===m.id)){
       const p=locate(m,r.uv)?.p;
       const choices=fragments.map(x=>locate(x,r.uv,p)).filter(Boolean).sort((a,b)=>a.p.distanceTo(p)-b.p.distanceTo(p));
       if(!choices.length)throw Error('Cut would orphan a material contact');
       updates.push(()=>{r.id=choices[0].m.id;r.near=p.toArray();});
     }
     // An attachment belongs to just one fragment, even at a duplicated lip.
     if(m.anchor){
       const owner=fragments.find(x=>locate(x,m.anchor.uv));
       for(const x of fragments)if(x!==owner){delete x.anchor;delete x.article;}
     }else for(const x of fragments.slice(1))delete x.article;
     return fragments;
   });
   if(this.profile)this.profile.topologyMs+=performance.now()-begin;
   const changed=after.filter(m=>!before.includes(m));if(!changed.length&&!severed.length)return false;
   updates.forEach(fn=>fn());this.meshes=after;this.seams=remaining;
   for(const s of severed)this.record('thread cut',{id:s.id,pieces:[s.a.id,s.b.id]});
   if(changed.length)this.record('cut',{start:start.toArray(),end:end.toArray(),pieces:changed.map(m=>m.id),
     faces:changed.map(m=>m.faces.length),depthM:depth});
   if(this.trace)this.trace({kind:'cut',seq:this.seq,start:start.toArray(),end:end.toArray(),depth,
     severed:severed.map(s=>s.id),seams:structuredClone(this.seams),holds:structuredClone(this.holds),
     pieces:changed.map(m=>{
       let minAltitudeM=Infinity;
       for(const f of m.faces){
         const twice=2*area(m,f);
         for(let j=0;j<3;j++){
           const a=m.uv[f[j]],b=m.uv[f[(j+1)%3]];
           minAltitudeM=Math.min(minAltitudeM,twice/Math.hypot(a[0]-b[0],a[1]-b[1]));
         }
       }
       return {id:m.id,faces:m.faces.length,massKg:mass(m),minAltitudeM};
     })});
   return true;
 }
 stitch(t,tip,clip=false){
   const layers=nearLayers(this.meshes,tip,clip?.012:.009);
   if(layers.length<2)return false;
   // A single piercing joins adjacent layers in depth order. Reserve
   // the entire thread path first so a short spool cannot half-commit.
   layers.sort((a,b)=>b.near[1]-a.near[1]);
   // Account for the run from the last puncture on the same material.
   const prev=this.seams.findLast(s=>s.tool===t.id&&s.a.id===layers[0].id);
   const spacing=prev?Math.hypot(...layers[0].uv.map((u,i)=>u-prev.a.uv[i])):0;
   const length=spacing+layers.slice(1).reduce((sum,b,i)=>sum+V(...layers[i].near).distanceTo(V(...b.near)),.004);
   if(!clip&&!(t.thread>=length))return false;
   if(!clip)t.thread-=length;
   for(let i=1;i<layers.length;i++){
     const a=layers[i-1],b=layers[i];
     const seam={id:this.id('join'),a:{...a},b:{...b},kind:clip?'clip':'stitch',tool:t.id,slack:clip?.002:.001,color:t.threadColor||'#e7d6c3'};
     // Nominal thread EA and breaking load, awaiting spool measurements.
     seam.spacingM=spacing;seam.threadSlackM=seam.slack;
     seam.stiffnessNPerM=clip?1600:(t.threadAxialN??4)/Math.max(.003,length);
     seam.strengthN=clip?6:(t.threadStrengthN??12);
     seam.slack=Math.max(seam.slack,(this.piece(a.id).material.thickness+this.piece(b.id).material.thickness)/2);
     this.seams.push(seam);this.record(seam.kind,{id:seam.id,pieces:[a.id,b.id]});
   }
   return true;
 }
 act(t,amount,handles){
   const old=t.press||0;t.press=amount;
   const engaged=amount>.55&&old<=.55;
   const at=(x,y,z)=>local(t,x,y,z);
   if(t.kind==='scissors'&&amount>old){
     // Intersection travels from pivot to tip during closing. The open
     // stroke has no cutting edge. Sample only the part that passed cloth.
     return this.slice(at(.03+.108*old,0,0),at(.03+.108*amount,0,0),.007);
   }
   if(t.kind==='machine'){
     const was=t.phase||0;t.phase=was+H*amount*7;
     const tip=at(0,.009,0);
     if(Math.floor(t.phase)>Math.floor(was)){
       if(!this.stitch(t,tip))return false;
       t.feedLeft=t.pitch;
       return true;
     }
     return false;
   }
   if(!engaged)return false;
   if(t.kind==='thread'){
     const receiver=this.tools.find(x=>['needle','machine'].includes(x.kind)&&V(...x.p).distanceTo(at(0,0,0))<.055);
     if(!receiver||t.thread<=0)return false;
     receiver.thread=(receiver.thread||0)+t.thread;receiver.threadColor=t.threadColor;t.thread=0;
     this.record('threaded',{id:receiver.id});return true;
   }
   if(t.kind==='needle'||t.kind==='clip'){
     const tip=at(.032,-.008,0);
     if(t.kind==='clip'&&this.seams.some(s=>s.tool===t.id)){
       this.seams=this.seams.filter(s=>s.tool!==t.id);this.record('unclipped',{id:t.id});return true;
     }
     return this.stitch(t,tip,t.kind==='clip');
   }
   if(t.kind==='ripper'){
     const tip=at(.047,0,0);
     const hit=this.seams.find(s=>s.kind==='stitch'&&[s.a,s.b].some(r=>this.point(r)?.distanceTo(tip)<.012));
     if(!hit)return false;
     this.seams.splice(this.seams.indexOf(hit),1);this.record('unpicked',{id:hit.id});return true;
   }
   if(t.kind==='tape'){
     const q=at(0,0,0);if(!t.zero){t.zero=q.toArray();this.record('tape-start',{id:t.id});}
     else {t.reading=q.distanceTo(V(...t.zero));this.record('length',{id:t.id,metres:t.reading});delete t.zero;}
     return true;
   }
   return false;
 }
 step(...args){return immediate(this.stepSteps(...args));}
 *stepSteps(pose,environment,command,progress,op,solve=stepCloth){
   // The solver journals numeric buffers. Keep the corresponding tool
   // and ownership changes atomic, including a cut earlier in this tick.
   // The first failed solve can introduce operation fields that were
   // absent on entry. Explicitly restore their initial undefined values.
   const saved={...this,op:this.op,changed:this.changed,done:this.done,lastReading:this.lastReading,
     peak:this.peak,initialYaw:this.initialYaw,padAngle:this.padAngle,source:this.source,
     tools:this.tools.map(t=>({...t})),events:this.events.slice(),
     seams:this.seams.map(s=>({...s,a:{...s.a},b:{...s.b}})),
     holds:Object.fromEntries(Object.entries(this.holds).map(([k,h])=>[k,{...h}])),
     viewer:this.viewer&&{...this.viewer}};
   const fit=this.meshes.map(m=>[m,m.anchor,m.article]);
   if(this.profile)this.profile.topologyMs=0;
   try{
     yield* this.advanceSteps(pose,environment,command,progress,op,solve);
     if(this.trace)this.trace({kind:'accepted',seq:this.seq,tools:this.tools,holds:this.holds,
       joins:this.seams,profile:this.profile,integration:this.observation.integration,
       pieces:this.meshes.map(m=>({id:m.id,faces:m.faces.length,tension:m.tension,contacts:m.contacts}))});
     return true;
   }catch(error){
     Object.assign(this,saved);
     // The next pose is not contiguous with the last accepted interval.
     this.lastPads=this.anchorGoals=null;
     for(const [m,anchor,article] of fit){
       if(anchor===undefined)delete m.anchor;else m.anchor=anchor;
       if(article===undefined)delete m.article;else m.article=article;
     }
     if(!(error instanceof RangeError&&error.detail))throw error;
     this.seq++;
     this.record('integration rejected',error.detail);
     this.observation={op,touches:{},effect:false,complete:!!command&&progress>=.997,failed:true,
       integration:{accepted:false,reason:error.message,...error.detail}};
     this.trace?.({kind:'rejected',seq:this.seq,...error.detail});
     return false;
   }
 }
 advance(...args){return immediate(this.advanceSteps(...args));}
 *advanceSteps(pose,environment,command,progress,op,solve=stepCloth){
   this.seq++;
   if(this.op!==op){this.op=op;this.initialYaw=null;this.changed=false;this.lastReading=null;this.peak=0;this.done=false;}
   const cmd=command,hand=cmd?.hand,active=cmd&&progress>=.35&&!this.done;
   const handles=[],touches={},held=new Set(),shapes=[...environment];
   const read=pair=>padReading(pair,!!(pose.physicalFrame||pose.silk));
   const previous=new Map();
   for(const t of this.tools)if(t.kind==='needle'||t.kind==='scissors')
     previous.set(t,{p:t.p.slice(),yaw:t.yaw});
   for(const side of ['left','right']){
     const pads=read(pose.pads?.[side]);
     let acquired=false;
     const barrier=point=>armBarrier(pose.joints,side,point,environment);
     if(active&&hand===side&&cmd.action==='take_textile'&&!this.holds[side]){
       const target=this.point(cmd);
       const obstruction=barrier(target);
       const ok=!obstruction&&pinchDepth(pads,target,this.gripRadius(cmd.id))>0;
       this.lastReading={hand:side,obstruction,padGap:pads?.gap??null,distance:pads&&target?pads.at.distanceTo(target):null,opposed:ok};
       if(ok&&progress>=.72){
         this.holds[side]={id:cmd.id,uv:cmd.uv,intent:cmd.goal,at:pads.at.toArray(),offset:target.sub(pads.at).toArray(),gap:pads.gap};this.changed=acquired=true;
       }
     }
     const r=this.holds[side];if(!r)continue;
     const tool=this.tool(r.id);
     // The articulated release opens during the first half of the stroke.
     // Wait for measured separation while still at the held point. A late
     // progress gate would misclassify the opening as accidental slip.
     const release=cmd?.action==='release_textile'&&cmd.id===r.id&&cmd.hand===side&&!this.done;
     const last=this.point(r),radius=this.gripRadius(r.id);
     const prior=acquired?pads:read(this.lastPads?.[side]);
     const depth=pinchDepth(prior??pads,last,radius);
     const opened=release&&openedPinch(prior,pads,last,radius,r.gap,r.at);
     let lost=!depth||!pads||pads.gap>=2*(pads.radius+radius)||
       // A rigid tool should still be inside the closing hand. A stale
       // offset cannot drag a detached tool back to a measured palm.
       tool&&!pinchDepth(pads,V(...r.offset).add(pads.at),radius);
     let yaw=tool?.yaw,blocked=barrier(pads?.at);
     if(blocked)lost=true;
     if(tool&&!lost&&!opened&&!acquired&&this.lastPads?.[side]){
       const goal=pads.at.clone().add(V(...r.offset));
       if(active&&cmd.id===tool.id&&hand===side&&cmd.action==='move_textile'){
         const axis=pads.a.clone().sub(pads.b);
         if(axis.x*axis.x+axis.z*axis.z>1e-7){
           const angle=Math.atan2(-axis.z,axis.x);
           if(this.initialYaw==null){this.initialYaw=tool.yaw;this.padAngle=angle;}
           yaw=this.initialYaw+Math.atan2(Math.sin(angle-this.padAngle),Math.cos(angle-this.padAngle));
         }
       }
       const predicted=last.clone().addScaledVector(V(tool.vx||0,tool.vy||0,tool.vz||0),H);
       if(predicted.distanceTo(goal)>pads.radius+radius)lost=true;
       else if(!last.equals(goal)||yaw!==tool.yaw){
         blocked=toolBarrier(tool,goal,yaw,[...environment,...this.tools.filter(t=>t!==tool).flatMap(t=>toolShapes(t))]);
         if(blocked)lost=true;
       }
     }
     if(lost||opened){
       if(tool)tool.press=0;
       delete this.holds[side];this.record(opened?'released':'lost contact',{id:r.id,hand:side,gapM:pads?.gap,heldGapM:r.gap,blocked});
       if(opened)this.changed=true;
       else{
         if(pads)touches[side]={id:r.id,at:pads.at.toArray(),gap:pads.gap,lost:true,forceEstimateN:0};
         if(hand===side&&['move_textile','take_textile'].includes(cmd?.action))this.changed=false;
       }
       continue;
     }
     // Restore a surviving pinch against the *present* material point.
     // An old origin would inject the missing segment as grip work.
     if(!this.lastPads?.[side]){
       r.at=pads.at.toArray();r.offset=last.clone().sub(pads.at).toArray();
     }
     const goal=pads.at.clone().add(V(...r.offset));
     const origin=!tool&&r.at?V(...r.at).add(V(...r.offset)):undefined;
     r.at=pads.at.toArray();held.add(r.id);touches[side]={id:r.id,at:r.at,gap:pads.gap,uv:r.uv};
     if(tool){
       const v=goal.clone().sub(last).divideScalar(H);
       tool.p=goal.toArray();tool.yaw=yaw;tool.vx=v.x;tool.vy=v.y;tool.vz=v.z;
       if(active&&cmd.id===tool.id&&hand===side){
         if(cmd.action==='operate_tool'){
           const pressure=T.MathUtils.clamp((r.gap-pads.gap)/.009,0,1);
           this.source=tool.id;
           if(this.act(tool,Math.min(pressure,cmd.pressure),handles))this.changed=true;
           this.source=null;
           this.peak=Math.max(this.peak,pressure);
           this.lastReading={hand:side,obstruction:blocked,padGap:pads.gap,pressure,peakPressure:this.peak,tool:tool.id};
         }
       }
     }else{
       // Assumed pad stiffness (N/m). Losing opposed contact removes
       // traction even if the action planner still wants to hold.
       const {response}=resolveMaterial(this.piece(r.id).material),indent=Math.min(2*depth,2*(pads.radius+radius)-pads.gap);
       const capacityN=2*response.staticFriction*180*indent;
       handles.push({...r,origin,goal,side,capacityN});
     }
   }
   if(this.viewer){
     const t=this.tool(this.viewer.id);
     if(t){t.p=this.viewer.goal.toArray();held.add(t.id);}
     else handles.push(this.viewer);
   }
   for(const t of this.tools){
     const clip=this.seams.find(s=>s.tool===t.id&&s.kind==='clip');
     if(clip&&!held.has(t.id)){
       t.p=this.point(clip.a).sub(local({...t,p:[0,0,0]},.032,-.008,0)).toArray();
     }else if(!held.has(t.id)){
       const old=V(...t.p);old.y-=t.bottom;
       t.vy=(t.vy||0)-9.81*H;
       const next=old.clone().addScaledVector(V(t.vx||0,t.vy,t.vz||0),H);
       for(const s of shapes)if(s.project(next,old))t.vx=t.vy=t.vz=0;
       if(next.y<0){t.vx=t.vy=t.vz=0;next.y=0;}
       t.p=next.add(V(0,t.bottom,0)).toArray();
     }
     if(t.kind==='machine'&&t.feedLeft>0){
       const advance=Math.min(t.feedLeft,t.pitch*.35),dir=V(0,0,-advance).applyAxisAngle(up,t.yaw);
       for(const a of nearLayers(this.meshes,local(t,0,.01,0),.016)){
         // The feed dogs drive the actual starting witness. A goal alone
         // would count the initial extension as stored elastic energy.
         const origin=V(...a.near);
         handles.push({...a,origin,goal:origin.clone().add(dir)});
       }
       t.feedLeft-=advance;
     }
     shapes.push(...toolShapes(t,previous.get(t)));
   }
   shapes.push(...fingerCapsules(pose.pads,this.lastPads));
   this.lastPads=structuredClone(pose.pads);
   let fitting;
   if(active&&progress>=.65&&['wear_textile','remove_textile'].includes(cmd.action)){
     const r=this.holds[hand],m=this.piece(cmd.id),joint=pose.joints?.[cmd.joint];
     if(r&&r.id===cmd.id&&m){
       const point=this.point(r),pads=read(pose.pads?.[hand]);
       if(cmd.action==='wear_textile'){
         fitting={id:m.id,hand,joint:cmd.joint,anchoring:m.fit?.anchoring!==false,
           ...fastenerContact(pose.joints,cmd.joint,point,m.material.thickness)};
       }
       if(cmd.action==='remove_textile'&&!this.changed){
         const joined=this.assembly(m.id);
         // A second panel may overlap the clasp. Unfasten only closures
         // actually pinched, preserving remote fasteners and sewn seams.
         for(const part of joined)if(part.anchor){
           const at=this.point({id:part.id,uv:part.anchor.uv});
           if(!pinchDepth(pads,at,part.material.thickness/2))continue;
           delete part.anchor;this.changed=true;
         }
         if(this.changed)this.record('unfastened',{id:m.id,pieces:joined.map(x=>x.id)});
       }
       else if(!this.changed&&fitting?.anchoring&&fitting.contact&&pinchDepth(pads,point,m.material.thickness/2)){
         // Bind once. Recomputing this offset on every solve makes a
         // supposedly fixed fastener creep along with a slipping hand.
         const offset=point.sub(V(...joint)).applyAxisAngle(up,-pose.yaw);
         offset.z/=m.fit?.depth??1;
         m.anchor={uv:r.uv.slice(),joint:cmd.joint,offset:offset.toArray()};
         this.record('fastened',{id:m.id,joint:cmd.joint,pieces:this.assembly(m.id).map(x=>x.id)});
         m.article=true;this.changed=true;
       }
     }
   }
   const anchorGoals=new Map();
   for(const m of this.meshes){
     const a=m.anchor,xyz=pose.joints?.[a?.joint];
     if(a&&xyz&&m.fit?.anchoring!==false){
       const offset=V(...a.offset);offset.z*=m.fit?.depth??1;
       const goal=offset.applyAxisAngle(up,pose.yaw).add(V(...xyz));
       handles.push({id:m.id,uv:a.uv,goal,origin:this.anchorGoals?.get(a)});
       anchorGoals.set(a,goal);
     }
   }
   const integration=yield* resultOf(solve(this.meshes,shapes,this.seams,handles,{profile:this.profile,trace:this.trace}));
   if(integration?.accepted===false)
     throw Object.assign(new RangeError(integration.reason??'Rejected cloth step'),{detail:integration});
   this.anchorGoals=anchorGoals;
   this.seams=this.seams.filter(s=>{
     if(!(s.forceEstimateN>s.strengthN))return true;
     this.record('join failed',{id:s.id,forceEstimateN:s.forceEstimateN,strengthN:s.strengthN});
     return false;
   });
   for(const h of handles)if(h.side&&touches[h.side]){
     const {side,slipM,forceEstimateN}=h;
     Object.assign(touches[side],{slipM,forceEstimateN,uncertainty:'constraint reaction with assumed pad stiffness'});
     const final=this.point(h);
     if(!pinchDepth(read(pose.pads?.[side]),final,this.gripRadius(h.id))){
       delete this.holds[side];touches[side].lost=true;
       this.record('lost contact',{id:h.id,hand:side});
       if(hand===side&&['move_textile','take_textile'].includes(cmd?.action))this.changed=false;
     }
   }
   for(const r of Object.values(this.holds))if(r.uv)r.near=this.point(r)?.toArray();
   if(fitting){
     const r=this.holds[hand],joint=pose.joints?.[fitting.joint];
     const point=r?.id===fitting.id?this.point(r):null;
     this.lastReading={...fitting,held:!!point,attached:!!this.piece(fitting.id)?.anchor,
       distanceAfterSolveM:joint&&point?point.distanceTo(V(...joint)):null};
   }
   if(active&&cmd.action==='move_textile'&&this.holds[hand]?.id===cmd.id){
     const r=this.holds[hand];
     this.changed=this.point(r).distanceTo(V(...cmd.goal))<.04;
     if(progress>=.997)r.intent=this.changed?cmd.goal:r.at;
   }
   if(cmd&&progress>=.997)this.done=true;
   this.observation={op,touches,integration,reading:this.lastReading,complete:!!this.done,effect:!!this.changed,
     shoulders:Object.fromEntries(Object.entries(pose.joints||{}).filter(([k])=>k.startsWith('UpperArm')))};
 }
}
