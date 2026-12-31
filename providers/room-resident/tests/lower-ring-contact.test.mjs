import {test} from 'node:test';
import assert from 'node:assert/strict';
import {supportOpenRows} from '../web/garments.js';
test('a closed material ring clears both posed supports without pulling free material to a target',()=>{
 const width=24,rows=2,at=(r,c)=>3*(r*width+c),B=new Float32Array(2*24*12);
 const panels=[];for(const [j,side] of [[0,'L'],[1,'R']]){
   panels.push([{labels:[['Skin.'+side,0,24]]},24]);
   for(let k=0;k<24;k++){const a=k*Math.PI/6,r=Math.floor(k/12);
     B[12*(j*24+k)]=j===0?1.1+Math.cos(a): -1.1+Math.cos(a);
     B[12*(j*24+k)+1]=r*2;B[12*(j*24+k)+2]=Math.sin(a);}
 }
 const sim={fabric:{B,base:panels},list:[]},rest=new Float64Array(rows*width*3);
 for(let r=0;r<rows;r++)for(let c=0;c<width;c++){const i=at(r,c),a=c*2*Math.PI/width;rest[i]=3*Math.cos(a);rest[i+1]=r*2;rest[i+2]=3*Math.sin(a)}
 const free=rest.slice(),v=new Float64Array(free.length);
 supportOpenRows(sim,free,v,rest,at,rows,width,3,.05,true);assert.deepEqual(free,rest);
 const crossed=rest.slice();for(let r=0;r<rows;r++)for(let c=0;c<width;c++)if(c%3===0){const i=at(r,c);crossed[i]*=.15;crossed[i+2]*=.15;}
 supportOpenRows(sim,crossed,v,rest,at,rows,width,3,.05,true);
 for(let r=0;r<rows;r++)for(let c=0;c<width;c++){const i=at(r,c);for(const x of [-1.1,1.1])assert.ok(Math.hypot(crossed[i]-x,crossed[i+2])>=.96);}
});
