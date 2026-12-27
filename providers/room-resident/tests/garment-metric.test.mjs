import {test} from 'node:test';
import {execFileSync} from 'node:child_process';
import {fileURLToPath} from 'node:url';
import assert from 'node:assert/strict';
import * as T from 'three';
import {FitGeometryError,garmentBarrier,refitSkirtShell,wardrobeMaterial} from '../web/garments.js';
import {beginShell,endShell,shellEnergy,solveShell} from '../web/textile_shell.js';

test('a long sweep retains first skin entry from either side and rejects impossible spacing',()=>{
 const skin={o:new T.Mesh(new T.BoxGeometry(.09,.09,.09,10,10,10)),k:'Surface'};
 const positions=skin.o.geometry.attributes.position,n=positions.count;
 const B=new Float32Array(n*12);
 for(let i=0;i<n;i++)for(let j=0;j<3;j++)B[i*12+j]=positions.array[i*3+j]/.0024;
 const barrier=garmentBarrier({fabric:{B,base:[[skin,n]]},list:[skin],contact15:{}});
 barrier.prepare();
 const run=(sign,dist,x=0)=>{
   const a=new T.Vector3(x,0,dist*sign),b=new T.Vector3(x,0,-dist*sign);
   barrier.limit(a,b);return b.z*sign;
 };
 for(const sign of [1,-1]){
   const short=run(sign,50),long=run(sign,5e8);
   assert.ok(short>=.045/.0024);
   assert.ok(Math.abs(short-long)<1e-5);
   assert.equal(run(sign,5e8,100),-5e8);
   assert.throws(()=>run(sign,1e20),FitGeometryError);
 }
});

test('the fitted periodic skirt retains material memory and dynamic node masses',()=>{
 const rows=12,cols=72,rest=[],h=1/120;
 const material=wardrobeMaterial('CourtTennisSkirt','bottom');
 for(let r=0;r<=rows;r++)for(let i=0;i<cols;i++){
   const a=i*2*Math.PI/cols,radius=55+r*(1+.5*Math.cos(a*18));
   rest.push(radius*Math.sin(a),460-r*10,.78*radius*Math.cos(a));
 }
 const shell=refitSkirtShell(rest,cols,rows,[1,1,1],material);
 for(let i=0;i<shell.m.p.length;i++){
   shell.m.prev[i].copy(shell.m.referenceP[i]);shell.m.p[i].copy(shell.m.referenceP[i]);
   if(i>=cols)shell.m.p[i].y-=.001;
 }
 beginShell(shell,h);for(let i=0;i<6;i++)solveShell(shell,h);endShell(shell,h);
 assert.ok(shell.m.relaxedStrain.some(v=>Math.abs(v)>0));
 for(const factors of [[.5,2,.5],[2,.5,2],[1.12,1.25,.96]]){
   const next=refitSkirtShell(rest,cols,rows,factors,material,shell);
   assert.deepEqual(next.inv,shell.inv);
   assert.equal(next.inv.filter(x=>!x).length,cols);
   assert.deepEqual(next.tris.flatMap(t=>t.q),shell.m.relaxedStrain);
   assert.notEqual(next.m.relaxedStrain,shell.m.relaxedStrain);
   const fresh=refitSkirtShell(rest,cols,rows,factors,material);
   assert.deepEqual(fresh.inv,shell.inv);
   fresh.m.referenceP.forEach((p,i)=>{fresh.m.p[i].copy(p);fresh.m.prev[i].copy(p);});
   const e=shellEnergy(fresh,h);
   assert.ok(e.membraneJ+e.bendingJ<1e-20);
 }
});

test('a moving frustum and repeated changes of fit retain every pleat and the closed seam',()=>{
 const script=fileURLToPath(new URL('../benchmarks/garment_metric.mjs',import.meta.url));
 const {records}=JSON.parse(execFileSync(process.execPath,[script],{encoding:'utf8'}));
 assert.equal(records.length,5);
 for(const record of records){
   assert.equal(record.minVisible,72*12*2);
   assert.equal(record.maxSeamGapM,0);
   assert.equal(record.maxRadialOverlapM,0);
 }
 assert.ok(records.at(-1).maxRadiusM<records.at(-2).maxRadiusM);
});
