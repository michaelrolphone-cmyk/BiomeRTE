import {test} from 'node:test';
import assert from 'node:assert/strict';

test('native Schur dual exactly preserves the hard constraints, stationarity and redundant rows',async()=>{
 const {schurContactSolution}=await import('../web/textile_contact_metric.js');
 // K=[[2,-1],[-1,2]], g=[1,1], J=[x>=0.3,y>=0.2,x>=0.3].
 const v=(a,b)=>Float64Array.from([a,b]),row=(ids,g,depth)=>({ids,g,depth,row:{depth}});
 const rows=[row([0],[1],.3),row([1],[1],.2),row([0],[1],.3)];
 const out=schurContactSolution(rows,[v(-1,-1),v(2/3,1/3),v(1/3,2/3),v(2/3,1/3)],100,1e-8);
 assert.ok(out.accepted);assert.ok(out.remaining<=1e-8);
 assert.ok(Math.abs(out.displacement[0]-.3)<1e-8&&Math.abs(out.displacement[1]-.2)<1e-8);
 const l=out.duals.map(r=>r.impulse),[x,y]=out.displacement;
 assert.ok(Math.abs(2*x-y+1-l[0]-l[2])<1e-8);
 assert.ok(Math.abs(2*y-x+1-l[1])<1e-8);
 assert.ok(l.every(x=>x>=0));
});
