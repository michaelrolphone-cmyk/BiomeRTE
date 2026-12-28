import * as T from 'three';import {GLTFLoader} from 'three/addons/loaders/GLTFLoader.js';import {buildBody} from '../web/body.js';import {decodePhysicalValue,encodePhysicalValue,equalPhysicalValue} from '../web/host_checkpoint.js';import {prepareObserverMaterials} from '../web/observer_scene.js';
async function run(){
 const compressed=await (await fetch('/pack')).arrayBuffer();const pack=await new Response(new Blob([compressed]).stream().pipeThrough(new DecompressionStream('gzip'))).arrayBuffer();const header=new DataView(pack),m=12+header.getUint32(0,true),p=m+header.getUint32(4,true),script=URL.createObjectURL(new Blob([pack.slice(p)],{type:'text/javascript'}));const [gltf,kit]=await Promise.all([new GLTFLoader().parseAsync(pack.slice(12,m),''),import(script)]);
 const scene=new T.Scene(),body=buildBody(scene),renderer=new T.WebGLRenderer(),cam=new T.PerspectiveCamera(43,1,.03,65),eye=new T.PerspectiveCamera(79,1,.045,40),phone=new T.PerspectiveCamera(83,9/16,.012,35);body.eyes.add(eye);body.phone.add(phone);phone.position.set(-.023,.057,-.008);await body.loadPortrait(gltf,pack.slice(m,p),{...kit,surfaceFibres:null});prepareObserverMaterials(body.root,renderer,cam,scene);
 const [state,encoded]=await Promise.all([fetch('/state').then(r=>r.json()),fetch('/checkpoint').then(r=>r.json())]),row=decodePhysicalValue(encoded),start=performance.now();
 await body.updateAsync({...state,wardrobeCheckpoint:row},state.clock);
 const readback=encodePhysicalValue(body.wardrobeCheckpoint());
 const normalize=x=>{delete x.controller.wall;delete x.controller.garment.previous;delete x.controller.garment.settleUntil;delete x.controller.tissue.lastTime;return x;};
 const exact=equalPhysicalValue(normalize(encoded),normalize(readback));if(!exact){
   const first=(a,b,p='root')=>{if(Object.is(a,b))return null;if(!a||!b||typeof a!=='object'||typeof b!=='object')return p;for(const k of new Set([...Object.keys(a),...Object.keys(b)])){if(!Object.hasOwn(a,k)||!Object.hasOwn(b,k))return p+'.'+k;const d=first(a[k],b[k],p+'.'+k);if(d)return d;}return null;};
   throw Error('Full native readback differs at '+first(encoded,readback));
 }
 return {exact,ms:performance.now()-start,entries:body.wardrobeCheckpoint()?.pattern.entries.map(e=>[e.slot,e.physical.topology.faces.length]),elapsed:state.physicalElapsed};
}
try{const result=await run();await fetch('/done',{method:'POST',body:JSON.stringify(result)});}catch(e){await fetch('/done',{method:'POST',body:JSON.stringify({error:e.message,stack:e.stack?.slice(0,1400)})});}
