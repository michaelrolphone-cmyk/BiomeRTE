import {localTextileOptions} from './textile_remote_client.js';
import {immediate,resultOf,retainedRigReaction} from './textile_async.js';
import * as T from 'three';
import {PhysicalIslandSleep,islandBounds,supportedIsland} from './physical_sleep.js';
import {H,CATCH_UP,poseStamp,sweepBreak,recoveryInterval,interpolatePose,collisionShapes,garmentSurface,interpolateCapsules,describeCollider,fingerCapsules} from './room_fabric.js';
import {sweptBounds,coupleSurfacesSteps} from './textile_physics.js';
import {roomTextileSteps,recordRoomFull} from './room_textile_lod.js';
import {roomAttention} from './physical_attention.js';
import {Workshop} from './textile_shop.js';
import {V} from './textile_mesh.js';
import {resolveMaterial} from './textile_presets.js';

function weave(material,width,length){
 const {color,pattern,roughness,construction}=resolveMaterial(material);
 const surface=new T.MeshStandardMaterial({color,roughness,side:T.DoubleSide});
 if(typeof document==='undefined')return surface;
 const canvas=document.createElement('canvas');canvas.width=canvas.height=256;
 const c=canvas.getContext('2d');if(!c?.fillRect)return surface;
 c.fillStyle='#ffffff';c.fillRect(0,0,256,256);
 c.fillStyle='rgba(30,30,35,.09)';
 for(let i=0;i<256;i+=4){c.fillRect(i,0,1,256);c.fillRect(0,i,256,1);}
 c.fillStyle='rgba(35,28,40,.46)';
 if(pattern==='stripe'||pattern==='check')c.fillRect(12,0,42,256);
 if(pattern==='check')c.fillRect(0,12,256,42);
 if(pattern==='dots')for(const x of [64,192])for(const y of [64,192]){c.beginPath();c.arc(x,y,19,0,Math.PI*2);c.fill();}
 const map=new T.CanvasTexture(canvas);map.colorSpace=T.SRGBColorSpace;
 map.wrapS=map.wrapT=T.RepeatWrapping;map.repeat.set(width/.08,length/.08);
 surface.map=map;
 // Keep the print out of the height field. A repeat unit has its own
 // physical pitch and follows the original, uncut UV coordinates.
 const repeat=construction?.repeat,counts=construction?.threadsPerMetre;
 if(repeat?.length&&counts){
   const rows=repeat.length,cols=repeat[0].length;
   const h=document.createElement('canvas');h.width=cols*16;h.height=rows*16;
   const ctx=h.getContext('2d');
   for(let j=0;j<rows;j++)for(let i=0;i<cols;i++)for(let k=0;k<16;k++){
     const z=Math.round(240*Math.sin(Math.PI*(k+.5)/16));
     ctx.fillStyle='rgb('+z+','+z+','+z+')';
     if(repeat[j][i])ctx.fillRect(i*16+k,j*16,1,16);
     else ctx.fillRect(i*16,j*16+k,16,1);
   }
   const bump=new T.CanvasTexture(h);
   bump.wrapS=bump.wrapT=T.RepeatWrapping;bump.repeat.set(width*counts[0]/cols,length*counts[1]/rows);
   surface.bumpMap=bump;surface.bumpScale=construction.surfaceRoughnessM??material.thickness*.25;
 }
 return surface;
}
function toolVisual(t){
 const group=new T.Group(),steel=0xc1cbd1,enamel=0xece5d8,ink=0x24404b,rose=0xbb4862;
 const part=(geometry,color,x,y,z)=>{
   const o=new T.Mesh(geometry,new T.MeshStandardMaterial({color,roughness:color===steel?.29:.62,metalness:color===steel?.78:.03}));
   o.position.set(x,y,z);o.castShadow=o.receiveShadow=true;group.add(o);return o;
 };
 const block=(x,y,z,w,h,d,c)=>part(new T.BoxGeometry(w,h,d),c,x,y,z);
 const spindle=(x,y,z,r,h,c)=>part(new T.CylinderGeometry(r,r,h,20),c,x,y,z);
 switch(t.kind){
 case 'table':
   block(0,-.022,0,1.22,.044,.7,0xc38c61);
   for(const x of [-.56,.56])for(const z of [-.30,.30])block(x,-.39,z,.04,.70,.04,ink);
   for(let i=0;i<=100;i++)block(-.5+i*.01,.0006,.32,.001,.001,i%10?.009:.022,ink);
   break;
 case 'machine':{
   block(.105,-.014,0,.36,.028,.19,enamel);block(.235,.105,0,.075,.21,.16,enamel);
   block(.112,.201,0,.314,.052,.115,enamel);block(-.003,.145,0,.061,.08,.085,ink);
   block(.105,.195,.059,.14,.01,.004,rose);block(0,.002,0,.06,.003,.075,steel);
   block(.008,.014,0,.015,.005,.026,steel);spindle(.193,.251,0,.016,.046,rose);
   spindle(.277,.175,0,.044,.025,ink).rotation.z=Math.PI/2;
   const needle=spindle(0,.056,0,.0016,.106,steel);
   group.userData.animate=t=>{needle.position.y=.058+.018*(1-Math.cos(2*Math.PI*(t.phase||0)));};
   break;
 }
 case 'scissors':{
   const blades=[];
   for(const sign of [-1,1]){
     const pivot=new T.Group();pivot.position.x=.03;group.add(pivot);
     const blade=block(.052,0,0,.112,.004,.009,steel),ring=part(new T.TorusGeometry(.018,.004,8,24),sign<0?ink:rose,-.054,0,0),arm=block(-.022,0,0,.055,.006,.009,steel);
     pivot.add(blade,ring,arm);blades.push([sign,pivot]);
   }
   spindle(.03,0,0,.006,.012,ink).rotation.x=Math.PI/2;
   group.userData.animate=t=>{for(const [sign,b] of blades)b.rotation.z=sign*(.055+.29*(1-t.press));};
   break;
 }
 case 'thread':
   spindle(0,0,0,.02,.058,t.threadColor);for(const y of [-.03,.03])spindle(0,y,0,.024,.005,enamel);break;
 case 'needle':{
   block(0,0,0,t.size[0],.002,.002,steel);
   const point=spindle(.032,0,0,.00045,.008,steel);
   group.userData.animate=t=>{
     const stroke=Math.min(1,(t.press||0)/.55);
     point.visible=stroke>0;point.scale.y=stroke;point.position.y=-.004*stroke;
   };
   break;
 }
 case 'ripper':
   block(0,0,0,t.size[0],.002,.002,steel).rotation.z=-.19;
   block(-.02,0,0,.06,.012,.012,rose);break;
 case 'clip':for(const sign of [-1,1])block(0,sign*.004,0,.066,.005,.02,rose).rotation.z=-sign*.12;break;
 case 'tape':spindle(0,0,0,.034,.021,0xfac856);spindle(0,.011,0,.011,.003,ink);break;
 }
 return group;
}
function release(o){
 o.removeFromParent();o.traverse(n=>{n.geometry?.dispose();n.material?.map?.dispose();n.material?.bumpMap?.dispose();n.material?.dispose();});
}
// The rig has its own clock. All room fabrics on the 45 Hz clock enter
// one transaction with the same collision shapes, grips and thread links.
// A sleeping or absent consumer never advances the other one twice.
export function sceneSolver(pose,shouldYield,transport,attention=()=>pose?.physicalAttention){
 let batchMeasured=false,singleInvalidated=false;
 function* solve(meshes,shapes,seams,handles,options){
   let report,body;
   // A solve with no coherent input sequence always stays here, including
   // non-adaptive clients. Do not reopen a per-frame network protocol.
   if(transport?.driver&&!batchMeasured&&!singleInvalidated){transport.driver.invalidate();singleInvalidated=true;}
   // Measure only active solver slices, excluding presentation/event loop
   // yields. Wall separately captures the actual frame duration.
   const localPhysicalCandidate=shouldYield&&transport?.localDriver?((...args)=>transport.localDriver.propose(...args,transport.owner)):undefined;
   const starts=new Map(),steps=roomTextileSteps(meshes,shapes,seams,handles,
     {...options,shouldYield,localPhysicalCandidate},attention(),starts),start=performance.now();
   let active=0,method='next',value;
   while(true){
     const t=performance.now(),r=steps[method](value);active+=performance.now()-t;
     if(r.done){report=r.value;break;}
     try{value=yield r.value;method='next';}catch(e){method='throw';value=e;}
   }
   if(batchMeasured||!transport?.driver?.policy)transport?.driver?.localSample?.(active,performance.now()-start,transport.owner,meshes,seams);
   body=pose?.textileSurfaces?.();
   if(body?.meshes.some(m=>m.rejection)){
     // The rig rolled back. Exchanging an impulse here would move the
     // room side while its equal and opposite reaction cannot commit.
     report.rigContact={accepted:false,reason:'Wardrobe trial rejected'};
   }else if(body?.meshes.length){
     // The posed wardrobe has its own metric frame history. The room
     // may just have resumed after rejecting or missing a frame even
     // when the wardrobe accepted its most recent trial.
     if(options?.sweepBreak)for(const m of body.meshes)
       m.worldStart?.forEach((p,i)=>p.copy(m.p[i]));
     const crossCandidate=shouldYield&&transport?.crossDriver?((...args)=>transport.crossDriver.propose(...args,transport.owner)):localPhysicalCandidate;
     // Reduced trials journal their own particles. Cross-clock CCD needs
     // the exact dense start, even if the final substep was very short.
     for(const [m,row] of starts)m.worldStart=row;
     try{
       const r=yield* coupleSurfacesSteps(meshes,body.meshes,H,()=>body.commit(),crossCandidate);
       if(r)report.rigContact=r;
     }finally{for(const m of starts.keys())delete m.worldStart;}
   }
   return report;
 }
 // A complete coherent plan has no future local feedback dependency.
 // Remote intervals share one guarded operation, never a WAN call per tick.
 solve.batch=function*(meshes,plan,seams,baseClock){
   if(!transport||!shouldYield||plan.length<2||typeof transport.driver?.proposeBatch!=='function')return null;
   // A locally validated sewn endpoint or reconstruction cannot be
   // speculated across even when only a later row requires the callback.
   if(plan.some(row=>localTextileOptions(row.options)))return null;
   batchMeasured=true;
   if(!(transport.driver.select?.(meshes,seams,plan[0].handles??[],plan[0].options,transport.owner)??true))return null;
   const batch=yield {kind:'textile-session',promise:transport.driver.proposeBatch(meshes,plan,seams,transport.owner,baseClock)};
   if(!batch)return null;
   const body=pose?.textileSurfaces?.();
   if(!batch.validate(body)){batch.reject();return null;}
   return {...batch,apply(i,live){
     const current=pose?.textileSurfaces?.();
     const report=batch.apply(i,live,current);if(!report)return null;
     // A precomputed remote batch operates on the complete chart.
     for(const m of meshes)recordRoomFull(m,'batch');
     if(current?.meshes.some(m=>m.rejection))report.rigContact={accepted:false,reason:'Wardrobe trial rejected'};
     else if(plan[i].options?.sweepBreak&&current?.meshes.length)for(const m of current.meshes)m.worldStart?.forEach((p,j)=>p.copy(m.p[j]));
     return report;
   }};
 };
 return shouldYield?solve:(...args)=>immediate(solve(...args));
}

export function textileController(root,catalog,items,sleepConfig={}){
 const island=new PhysicalIslandSleep({quietSeconds:45*H,...sleepConfig});let restoreSleep=null;
 const layer=new T.Group();layer.name='Workroom';const views=new Map();
 let previousStamp,previousJoints,shop,last,carry=0,dirty=false,rest=0,signature='',lastSent=0,pointer=null,previousAuthority=false;
 let packetFrame,packetRevision,packetEpoch;
 const durable=()=>({...shop.snapshot(),...(island.certificate()?{sleepState:{...island.certificate(),checkpoint:{seq:shop.seq}}}: {})});
 function render(){
   const present=new Set();
   function item(row,create,stamp=''){
     present.add(row.id);
     let view=views.get(row.id);
     if(view&&view.userData.stamp!==stamp){release(view);views.delete(row.id);view=null;}
     if(!view){
       view=create();view.name=row.id;view.userData.stamp=stamp;
       let i=0;
       view.traverse(n=>{if(n.isMesh){
         n.name=row.id+(n===view?'':'/'+i++);n.userData.workshop=row.id;
         n.userData.system=row.material?'textile':'sewing-tool';
       }});
       views.set(row.id,view);layer.add(view);
     }
     return view;
   }
   for(const m of shop.meshes){
     const obj=item(m,()=>{
       const geo=new T.BufferGeometry();
       geo.setIndex(m.faces.flat());
       geo.setAttribute('position',new T.BufferAttribute(new Float32Array(m.p.length*3),3).setUsage(T.DynamicDrawUsage));
       geo.setAttribute('uv',new T.Float32BufferAttribute(m.uv.flatMap(([x,y])=>[x/m.width,y/m.length]),2));
       const o=new T.Mesh(geo,weave(m.material,m.width,m.length));o.castShadow=o.receiveShadow=true;return o;
     },m.revision);
     const g=obj.geometry,a=g.attributes.position;m.p.forEach((v,i)=>v.toArray(a.array,i*3));a.needsUpdate=true;
     g.computeVertexNormals();g.computeBoundingSphere();g.computeBoundingBox();
   }
   for(const t of shop.tools){
     const o=item(t,()=>toolVisual(t));o.position.fromArray(t.p);o.rotation.y=t.yaw;o.userData.animate?.(t);
   }
   for(const seam of shop.seams){
     const a=shop.point(seam.a),b=shop.point(seam.b);if(!a||!b)continue;
     const dot=item(seam,()=>new T.Mesh(new T.SphereGeometry(.0024,8,6),new T.MeshStandardMaterial({color:seam.color})));
     dot.position.copy(a).lerp(b,.5);dot.scale.y=1+a.distanceTo(b)/.0048;
     if(a.distanceToSquared(b)>1e-12)dot.quaternion.setFromUnitVectors(V(0,1,0),b.sub(a).normalize());
   }
   for(const [id,o] of views)if(!present.has(id)){release(o);views.delete(id);}
   layer.updateWorldMatrix(true,true);
 }
 return {
   layer,awake:()=>!!shop&&(!island.sleeping||!!pointer||!!Object.keys(shop.holds).length),
   sleepStatus:()=>({sleeping:island.sleeping,quietSeconds:island.elapsed,reason:island.reason,measurement:island.measurement??null}),
   get shop(){return shop;},
   checkpoint(mesh){
     let record=null;
     if(shop){
       // Include in-progress cuts, tool feed, pinch history, and the exact
       // disposable state the next Workshop.stepSteps will transact against.
       const {profile,trace,meshes,anchorGoals,...runtime}=shop;
       // anchorGoals is keyed by the actual live anchor, not a value-equal
       // copy of that object. Use stable article IDs on the wire.
       record={...runtime,anchorGoals:anchorGoals&&meshes.filter(m=>anchorGoals.has(m.anchor))
         .map(m=>[m.id,anchorGoals.get(m.anchor)]),pieces:meshes.map(m=>({...m})),shells:meshes.map(mesh)};
     }
     return {shop:record,previousStamp,previousJoints,last,carry,dirty,rest,signature,previousAuthority,
       lastSent:Number.isFinite(lastSent)?lastSent:null,pointer,packetFrame,packetRevision,packetEpoch,sleepState:island.checkpoint()};
   },
   restoreCheckpoint(row,installMesh,shift,reportShift=shift){
     let next=null;
     if(row.shop){
       const {pieces,shells,anchorGoals,...runtime}=row.shop;
       next=new Workshop({...runtime,pieces:[]});
       Object.assign(next,runtime,{meshes:pieces});
       if(shells.length!==pieces.length)throw RangeError('Workshop topology changed');
       pieces.forEach((m,i)=>installMesh(m,shells[i]));
       next.anchorGoals=anchorGoals&&new Map(anchorGoals.map(([id,point])=>{
         const anchor=next.piece(id)?.anchor;
         if(!anchor)throw RangeError('Unbound workshop anchor');
         return [anchor,point];
       }));
     }
     this.invalidate();
     shop=next;if(row.sleepState)island.restoreCheckpoint(row.sleepState);
     ({previousStamp,previousJoints,last,carry,dirty,rest,signature,pointer,packetFrame,packetRevision,packetEpoch}=row);
     previousAuthority=row.previousAuthority??!!previousStamp;
     if(previousStamp)previousStamp.wall+=shift;
     if(last!=null)last+=shift;
     lastSent=row.lastSent===null?-Infinity:row.lastSent+reportShift*1000;
     if(shop){if(!layer.parent)root.add(layer);render();}
     else layer.removeFromParent();
   },
   presentAccepted(){if(shop)render();return shop?.snapshot();},
   invalidate(){
     for(const o of views.values())release(o);
     views.clear();shop=previousStamp=previousJoints=pointer=last=null;
     dirty=false;carry=rest=0;island.invalidate();restoreSleep=null;lastSent=-Infinity;signature='';previousAuthority=false;
   },
   input(command,camera,scene){
     if(!shop)return false;
     const {phase,x,y,id}=command;
     if(phase==='end'&&pointer?.id===id){pointer=null;shop.viewer=null;island.reset('released viewer');rest=0;return true;}
     if(!Number.isFinite(x)||!Number.isFinite(y))return false;
     const ray=new T.Raycaster();ray.setFromCamera({x,y},camera);
     if(phase==='start'){
       const meshes=[];scene.traverseVisible(o=>{if(o.isMesh&&o.material?.visible!==false&&o.material?.opacity!==0)meshes.push(o);});
       const hit=ray.intersectObjects(meshes,false)[0],key=hit?.object.userData.workshop;
       if(!key)return false;
       const m=shop.piece(key),tool=shop.tool(key);if(!m&&!tool)return false;
       const plane=new T.Plane().setFromNormalAndCoplanarPoint(camera.getWorldDirection(V()),hit.point);
       const offset=tool?V(...tool.p).sub(hit.point):V();pointer={plane,offset,id};
       shop.viewer={id:key,goal:hit.point.clone().add(offset),uv:m?[hit.uv.x*m.width,hit.uv.y*m.length]:undefined};
     }else if(phase==='move'&&pointer?.id===id){
       const q=ray.ray.intersectPlane(pointer.plane,V());if(q)shop.viewer.goal.copy(q).add(pointer.offset);
     }else return false;
     island.reset('viewer interaction');rest=0;return true;
   },
   update(...args){return immediate(this.updateSteps(...args));},
   *updateSteps(state,rig,authority,wall=performance.now()/1000,withSheet,shouldYield,transport){
     const begin=performance.now();
     this.elapsedMs=0;this.profile=null;
     const saved=state.textiles;
     if(!saved){previousAuthority=false;island.invalidate();restoreSleep=null;if(shop){for(const o of views.values())release(o);views.clear();layer.removeFromParent();shop=null;}return;}
     if(!layer.parent)root.add(layer);
     if(!shop||shop.epoch!==saved.epoch||!authority&&saved.seq!==shop.seq||authority&&saved.seq>shop.seq){
       shop=new Workshop(saved);previousStamp=previousJoints=null;pointer=null;island.invalidate();restoreSleep=saved.sleepState?.checkpoint?.seq===saved.seq?saved.sleepState:null;rest=0;carry=H;last=wall;dirty=false;render();
     }
     if(!authority){previousAuthority=false;previousStamp=previousJoints=null;shop.lastPads=null;dirty=false;return;}
     if(!previousAuthority){last=wall;carry=H;previousAuthority=true;}
     const cmd=state.textileOperation,pose=rig?.()||{};pose.yaw=state.yaw||0;
     const stamp=poseStamp(state,wall,authority),reset=sweepBreak(previousStamp,stamp);
     if(reset&&reset!=='clock-gap'){island.reset(reset);rest=0;}
     carry=recoveryInterval(previousStamp,stamp)??(carry+Math.max(0,Math.min(CATCH_UP,wall-last)));
     last=wall;

     if(reset){
       if(reset==='reposition'){
         shop.repositionWorn(previousStamp,stamp);
         for(const [hand,hold] of Object.entries(shop.holds)){
           if(saved.holds?.[hand]?.id===hold.id)continue;
           delete shop.holds[hand];
           const tool=shop.tool(hold.id);if(tool)tool.press=0;
           shop.record('lost contact',{id:hold.id,hand});
         }
       }
       previousJoints=shop.lastPads=shop.anchorGoals=null;
     }
     const shapeStart=performance.now();
     const shapes=collisionShapes(catalog,state.objects||{},pose.joints,items,previousJoints);
     if(!pose.textileSurfaces&&pose.garmentSurface)shapes.push(garmentSurface(pose.garmentSurface));
     const quilt=state.quiltSurface?.positions;
     if(quilt&&!withSheet){
       const cover=garmentSurface(add=>{for(let i=0;i<quilt.length;i+=3)add(quilt[i]/1000,quilt[i+1]/1000,quilt[i+2]/1000);});
       cover.id='quilt';shapes.push(cover);
     }
     const bounds=islandBounds(shop.meshes,shop.tools),observedShapes=shapes.concat(fingerCapsules(pose.pads,shop.lastPads));
     const worn=pose.textileSurfaces?.();
     const cross=!!worn?.meshes?.some(m=>sweptBounds(m).intersectsBox(bounds));
     const quiltMesh=withSheet?.mesh?.(),quiltAwake=withSheet?.awake?.();
     const horizon=Math.max(H,carry);
     const quiltNear=!!quiltMesh&&sweptBounds(quiltMesh,quiltAwake?horizon:0).intersectsBox(bounds);
     // Coupled islands cannot sleep independently while the adjacent
     // material is being driven. Without a current quilt mesh, the existing
     // shared solve remains conservative until its first authoritative view.
     const active=!!(cmd||pointer||shop.viewer||Object.keys(shop.holds).length||
       shop.meshes.some(m=>m.anchor&&m.fit?.anchoring!==false)||shop.tools.some(t=>t.feedLeft>0)||
       shop.seams.some(s=>s.kind==='clip')||cross||withSheet&&(!quiltMesh||state.fabricOperation||state.fabricHold||quiltNear&&quiltAwake));
     island.environment(bounds,observedShapes,describeCollider,[
       shop.meshes.map(m=>[m.id,m.revision??0,m.material?.name,m.faces.length]),
       shop.seams,shop.tools.map(t=>[t.id,t.kind,t.size,t.bottom]),quiltNear?state.quiltSurface?.seq:null]);
     if(active){island.reset('active physical dependency');restoreSleep=null;}
     if(restoreSleep){if(!active&&island.restore(restoreSleep))shop.observation=structuredClone(saved.observation??{});restoreSleep=null;}
     if(island.sleeping&&!active){
       previousStamp=stamp;previousJoints=pose.joints&&structuredClone(pose.joints);shop.lastPads=pose.pads&&structuredClone(pose.pads);
       carry=0;return;
     }
     if(carry<H)return;
     const solveStart=performance.now(),count=Math.floor(carry/H);let steps=0;
     const stats=this.measure?{}:null;
     if(stats)shop.profile={};
     if(this.trace)shop.trace=this.trace;
     const solve=sceneSolver(pose,shouldYield,transport,()=>roomAttention(state,currentPose(steps),shop));
     let failed=false,checkpointSafe=true;
     const startPads=shop.lastPads;
     const currentPose=i=>({...pose,silk:state.silk,joints:interpolatePose(previousJoints,pose.joints,i/count),pads:interpolatePose(startPads,pose.pads,i/count)});
     const environment=i=>interpolateCapsules(shapes,(i-1)/count,i/count);
     let prepared=null,cursor=0,coupled=null,applied=false,prefixClock=null;
     // The quilt and workroom clocks need not have the same backlog. Only
     // plan the shared prefix. A gripped cloth, advancing feed or clipped
     // tool needs the previous geometry before it can supply its next input.
     function* prepare(sheet=[],limit=count-steps,sheetReset,baseClock){
       const n=Math.min(limit,count-steps);
       if(n<2||!transport||!shouldYield||failed||cmd||shop.viewer||shop.profile||shop.trace||
          Object.keys(shop.holds).length||shop.meshes.some(m=>m.anchor)||
          shop.tools.some(t=>t.feedLeft>0)||shop.seams.some(s=>s.kind==='clip'))return;
       const meshes=shop.meshes.concat(sheet);
       if(!meshes.length)return;
       // Reuse the actual gravity, supports, moving tool shafts, and pad
       // interpolation. Only this disposable tool journal advances. Stop
       // every preview before the first solver call or acceptance logic.
       const preview=new Workshop({seq:shop.seq,tools:shop.tools,pieces:[],seams:[],holds:{},events:[]});
       preview.lastPads=shop.lastPads;
       function* capture(_,colliders,seams,handles){
         yield {shapes:colliders,handles,options:{dt:H,sweepBreak:reset||sheetReset}};
       }
       const plan=[];
       for(let i=steps+1;i<=steps+n;i++){
         const input=preview.advanceSteps(currentPose(i),environment(i),null,0,'',capture);
         const row=input.next();input.return();
         if(row.done||row.value.handles.length)return;
         plan.push(row.value);
       }
       prepared=yield* solve.batch(meshes,plan,shop.seams,baseClock);cursor=0;
       if(baseClock)coupled=prepared;
     }
     // Sample targets and their moving colliders at the same physical time.
     // A complete render-frame jump in the first catch-up step otherwise
     // concentrates all of the motion at one end of the sweep.
     function* tick(sheet=[],extra=[],sheetReset){
       steps++;
       const sampleBefore=island.before(shop.meshes,shop.tools);
       let result;
       function* together(panels,colliders,seams,handles,options){
         const live={meshes:panels.concat(sheet),shapes:colliders,seams,handles:handles.concat(extra),options:{...options,sweepBreak:reset||sheetReset}};
         if(prepared){
           result=prepared.apply(cursor++,live);
           applied=!!result&&prepared===coupled;
           if(!result||cursor>=prepared.length)prepared=null;
         }
         if(!result)result=yield* resultOf(solve(live.meshes,colliders,seams,live.handles,live.options));
         return result;
       };
       const ok=yield* shop.stepSteps(currentPose(steps),environment(steps),cmd,state.textileProgress??state.progress,state.actionId||'',together);
       carry-=H;
       if(stats){
         for(const [k,v] of Object.entries(shop.profile))stats[k]=(stats[k]||0)+v;
         const report=shop.observation.integration;
         for(const k of ['substeps','retries','iterationRetries','workBoundJ','unresolvedJ'])
           stats[k]=(stats[k]||0)+(report[k]||0);
         stats.rejected=(stats.rejected||0)+Number(!ok);
         stats.checked=(stats.checked||0)+Number(!!report.checked);
       }
       const reaction=retainedRigReaction(result?.rigContact);
       if(reaction)checkpointSafe=false;
       const supported=supportedIsland(shop.meshes,shop.tools,shop.seams);
       island.observe(sampleBefore,shop.meshes,{tools:shop.tools,dt:H,supported,active:active||reaction||sheet.length>0,
         report:ok?(shop.observation.integration??{checked:!shop.meshes.length}):{accepted:false}});
       if(!ok){carry=0;failed=true;checkpointSafe=false;}
       return result??shop.observation.integration;
     }
     if(withSheet){
       const combine=(meshes,colliders,seams,handles,options)=>{
         if(steps<count&&!failed){
           const next=tick(meshes,handles,options?.sweepBreak);
           return shouldYield?next:immediate(next);
         }
         return solve(meshes,colliders,seams,handles,options);
       };
       combine.wake=mesh=>{
         const box=sweptBounds(mesh,H);
         return shop.meshes.some(m=>box.intersectsBox(sweptBounds(m,horizon)))||shop.tools.some(t=>!t.p?.every(Number.isFinite)||!t.size?.every(Number.isFinite)||box.intersectsBox(islandBounds([], [t], horizon)));
       };
       // Consume results through the ordinary tick, so both owners retain
       // their own per-frame journals, rejection and publication boundaries.
       combine.batch=(sheet,plan,seams,baseClock)=>prepare(sheet,plan.length,plan[0].options.sweepBreak,baseClock);
       // The sheet can advance locally beyond the shared prefix. Capture
       // its real clock only after the corresponding workshop tick commits
       // or rolls back, then acknowledge that prefix once on loopback.
       combine.checkpoint=()=>({safe:checkpointSafe,workshop:checkpointSafe&&shop.seq>saved.seq?{revision:state.roomRevision,physicalEpoch:state.physicalEpoch,physicalFrame:pose.physicalFrame,state:durable()}:null});
       combine.quiltBoundary=clock=>{
         if(applied)prefixClock={...clock};
         applied=false;
       };
       yield* resultOf(withSheet(combine));
       if(prefixClock&&coupled?.finalize)yield {kind:'textile-session',promise:coupled.finalize(prefixClock)};
     }
     if(!prepared&&steps<count)yield* prepare();
     while(steps<count&&!failed){
       yield* tick();
       if(shouldYield&&!failed&&steps<count)yield {kind:'accepted-material',checkpoint:checkpointSafe?{workshop:{revision:state.roomRevision,physicalEpoch:state.physicalEpoch,physicalFrame:pose.physicalFrame,state:durable()}}:null};
     }
     shop.profile=undefined;
     previousStamp=failed?null:stamp;
     previousJoints=!failed&&pose.joints&&structuredClone(pose.joints);
     packetFrame=pose.physicalFrame;packetRevision=state.roomRevision;packetEpoch=state.physicalEpoch;
     const syncStart=performance.now();
     rest=island.sleeping?45:0;dirty=true;render();const finish=performance.now();this.elapsedMs=finish-begin;
     this.profile={pose:shapeStart-begin,shapes:solveStart-shapeStart,solve:syncStart-solveStart,sync:finish-syncStart,steps,...stats};
   },
   pending(state,now=performance.now()){
     if(!shop||!dirty||shop.epoch!==state.textiles?.epoch||packetRevision!==state.roomRevision||
        packetEpoch!==state.physicalEpoch||shop.observation.op!==(state.actionId||''))return;
     if(!Number.isFinite(state.physicalRecoveryStep)&&!state.execution?.save&&now-lastSent<250&&!shop.observation.failed&&!shop.done&&rest<45)return;
     lastSent=now;
     return {revision:packetRevision,physicalEpoch:packetEpoch,physicalFrame:packetFrame,state:durable(),settled:island.sleeping};
   },
   ack(epoch,seq){if(shop?.epoch===epoch&&shop.seq===seq)dirty=false;}
 };
}
