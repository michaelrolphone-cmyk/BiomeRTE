// Preload on a dedicated parity run of an existing Node fixture. Stream a
// digest of each step, including every input collider, output mesh, material
// history, contact, grip, seam and adaptive decision. No private inputs saved.
// This deliberately includes serialization and is unsuitable for timing.
import {registerHooks} from 'node:module';
import {readFileSync} from 'node:fs';
import {createHash} from 'node:crypto';
const hash=createHash('sha256');
let count=0;
function save(value){
 hash.update(JSON.stringify(value,(_,x)=>{
   if(typeof x==='number'&&!Number.isFinite(x))throw Error('Nonfinite physical field');
   if(x instanceof Set)return [...x];
   return x;
 }));
 hash.update('\n');
}
globalThis[Symbol.for('cloth receipts')]=fn=>function(meshes,shapes,seams,grips,options){
 save([meshes,shapes.map(({id,bounds,segment})=>[id,bounds,segment]),seams,grips]);
 const r=fn(meshes,shapes,seams,grips,options);
 save([meshes,seams,grips,r]);count++;
 return r;
};
registerHooks({load(url,context,next){
 if(!url.endsWith('/web/textile_physics.js'))return next(url,context);
 const source=readFileSync(new URL(url),'utf8')+'\nstepCloth=globalThis[Symbol.for("cloth receipts")](stepCloth);';
 return {format:'module',source,shortCircuit:true};
}});
process.once('beforeExit',()=>{
 if(!count)throw Error('No cloth samples');
 console.error(JSON.stringify({count,sha256:hash.digest('hex')}));
});
