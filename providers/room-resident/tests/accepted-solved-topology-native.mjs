// Opt-in enrolled physical fixture. Only local accepted geometry is compared;
// no images, media, body data or model binaries are written or exported.
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {pathToFileURL} from 'node:url';
import {join} from 'node:path';
import {Scene,Vector3} from 'three';
import {modelNodes,readPose,posePlayer} from '../web/observer_scene.js';
const source=process.env.PROVIDER_ROOT;
const {loadRig}=await import(pathToFileURL(join(source,'train_movement.mjs')));
const {buildBody}=await import(pathToFileURL(join(source,'web/body.js')));
const {withOutfitPattern}=await import(pathToFileURL(join(source,'web/ivory-cloud.js')));
const saved=JSON.parse(readFileSync(process.env.STATE_PATH,'utf8')),pack=readFileSync(process.env.PORTRAIT_PACK);
let sim;const {gltf,physics,kit}=await loadRig(pack),body=buildBody(new Scene());
class Measured extends kit.Mechanics{constructor(...args){super(...args);sim=this;}}
await body.loadPortrait(gltf,physics,{...kit,Mechanics:Measured,surfaceFibres:null});
sim.wardrobeTextiles.adaptiveResolution=true;
const state=withOutfitPattern({...saved,action:'wait',silk:true,progress:0});
const begin=performance.now();await body.updateAsync(state,state.clock);
const report=sim.wardrobeTextiles.pattern?.report;assert.equal(report?.accepted,true,'genuine enrolled pattern not accepted');
const raw=root=>{const nodes=[];function walk(o){if(o.name==='Portrait hair detail'||o.isCamera)return;nodes.push(o);for(const c of o.children)walk(c)}walk(root);return nodes};
const parentRaw=raw(body.root),sourceNodes=modelNodes(body.root);
const packet=structuredClone({...readPose(sourceNodes),identity:'actual accepted enrolled',immediate:true});
const solved=packet.shapes.filter(x=>x.solved);assert.equal(solved.length,2,'both actual reconstructed articles expected');
const copy=await loadRig(pack),child=buildBody(new Scene());await child.loadPortrait(copy.gltf,copy.physics,copy.kit);
const childRaw=raw(child.root),childNodes=modelNodes(child.root);
console.log(JSON.stringify({type:'enrolledTopology',parentRaw:parentRaw.length,childRaw:childRaw.length,logicalParent:sourceNodes.length,logicalChild:childNodes.length,solveWallMs:performance.now()-begin,articles:solved.map(x=>({name:sourceNodes[x.i].name,vertices:x.attrs.position.length/3,indices:x.index.length}))}));
assert.equal(parentRaw.length,childRaw.length+2,'actual independent boot mismatch reproduced');
assert.equal(sourceNodes.length,childNodes.length,'logical topology must map exact enrolled source');
const player=posePlayer(child.root);player.accept(packet,0);assert.equal(player.present(1),true);
for(const item of solved){
 const src=sourceNodes[item.i],dst=childNodes[item.i];
 assert.equal(dst.isSkinnedMesh,false);assert.equal(dst.geometry.index.array.length,item.index.length);
 assert.deepEqual(dst.geometry.index.array,item.index);
 for(const [k,arr] of Object.entries(item.attrs))assert.deepEqual(dst.geometry.attributes[k].array,arr);
 assert.deepEqual(dst.getVertexPosition(0,new Vector3()).toArray(),Array.from(item.attrs.position.slice(0,3)));
 assert.equal(!!dst.material.map,!!src.material.map);assert.equal(dst.material.vertexColors,src.material.vertexColors);
 assert.equal(dst.visible,src.visible);
}
console.log(JSON.stringify({type:'acceptedDensePresentation',articles:solved.length,vertices:solved.map(x=>x.attrs.position.length/3),triangles:solved.map(x=>x.index.length/3),exact:true}));
