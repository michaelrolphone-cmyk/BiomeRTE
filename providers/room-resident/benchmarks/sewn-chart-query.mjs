// Isolated chart lookup and residual construction. No simulation interval.
// Run this unchanged in both trees, with pinned dependencies in each.
import {createHash} from 'node:crypto';
import {Vector3} from 'three';
import {bindSewnChart} from '../web/wardrobe_textiles.js';

const n=Number(process.argv[2]??96),count=Number(process.argv[3]??5);
if(!Number.isSafeInteger(n)||n<2||!Number.isSafeInteger(count)||count<1)
  throw Error('Expected a positive grid size and sample count');
const uv=[],faces=[],reference=[];
for(let y=0;y<=n;y++)for(let x=0;x<=n;x++){
  const j=uv.length;
  uv.push([x/n,y/n]);
  reference.push(new Vector3(x/n,y/n,.001*Math.cos(x/5)*Math.cos(y/5)));
  if(x&&y)faces.push([j-n-2,j-n-1,j],[j-n-2,j,j-1]);
}
const sites=[...uv.keys()],panel={used:new Set(sites),pattern:{faces,uv}},coarse={uv,faces,sites};
const ms=[];
let digest;
for(let i=0;i<=count;i++){
  const start=performance.now();
  const {bindings}=bindSewnChart(panel,reference,coarse);
  ms.push(performance.now()-start);
  if(bindings.size!==uv.length)throw Error('Incomplete material addresses');
  const current=createHash('sha256').update(JSON.stringify([...bindings])).digest('hex');
  if(digest&&digest!==current)throw Error('Inconsistent material bindings');
  digest=current;
}
const coldMs=ms.shift();
console.log(JSON.stringify({kind:'synthetic-material-binding-only',node:process.version,vertices:uv.length,
  faces:faces.length,coldMs,warmMs:ms,medianWarmMs:ms.toSorted((a,b)=>a-b)[Math.floor(count/2)],digest}));
