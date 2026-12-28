import test from 'node:test';
import assert from 'node:assert/strict';
import {transitionSupportDomain} from '../web/textile_transition_embedding.js';

function chart(stride,rows){
 const faces=[];
 for(let r=1;r<rows;r++)for(let c=0;c<stride-1;c++){
  const i=r*stride+c;faces.push([i-stride,i-stride+1,i],[i,i-stride+1,i+1]);
 }
 return faces;
}
test('local branch admission follows actual incident source material, not garment name, size or counts',()=>{
 for(const [stride,split,rows] of [[5,3,8],[85,23,48],[12,1,4]]){
  const faces=chart(stride,rows),domain=transitionSupportDomain(faces,split,stride);
  assert(domain.containsSite((split-1)*stride+Math.min(2,stride-1)));
  const local=faces.find(f=>f.some(i=>Math.floor(i/stride)===split)&&f.some(i=>Math.floor(i/stride)===split-1));
  assert(local&&domain.containsFace(local));
  const exterior=faces.find(f=>f.some(i=>Math.abs(Math.floor(i/stride)-split)>1));
  assert(exterior&&!domain.containsFace(exterior));
 }
});
test('previously qualified Short row22 material remains in same actual branch support at split23',()=>{
 const d=transitionSupportDomain(chart(85,45),23,85);
 for(const i of [1890,1891,1892,1893,1932,1933,1934])assert(d.containsSite(i));
 assert(!d.containsSite(400));
});
test('unrelated disconnected material cannot be accidentally admitted by its numerical address alone',()=>{
 const f=[[14,15,20],[20,21,26],[0,1,6]];const d=transitionSupportDomain(f,3,6);
 assert(d.containsFace(f[0]));assert(d.containsFace(f[1]));assert(!d.containsFace(f[2]));
});

test('failed admission survives regenerated native groups without freezing changed authored source',async()=>{
 const {fittedAdmissionSource,sameFittedAdmissionSource}=await import('../web/native_fitted_runtime.js');
 const make=(source=[0,1,2],pattern=[0,1,2])=>({parts:[{mesh:{it:{id:'article',source:Float32Array.from(source),o:{geometry:{userData:{garmentPattern:Uint32Array.from(pattern)}}}}},start:0,i:0,begin:0,count:3}]});
 const c={key:'native-group'},a=make(),saved=fittedAdmissionSource(c,a,'id',true);
 assert(sameFittedAdmissionSource(saved,fittedAdmissionSource({key:'native-group'},make(),'new-id')));
 a.parts[0].mesh.it.source[0]=5;
 assert(!sameFittedAdmissionSource(saved,fittedAdmissionSource(c,a,'id')));
 assert(!sameFittedAdmissionSource(saved,fittedAdmissionSource(c,make([0,1,2],[0,2,1]),'id')));
 assert(!sameFittedAdmissionSource(saved,fittedAdmissionSource({key:'different-group'},make(),'id')));
});

test('first native frame lazily freezes the exact authored index, not the later culled visible index',async()=>{
 const {fittedAdmissionSource,sameFittedAdmissionSource}=await import('../web/native_fitted_runtime.js');
 const full=Uint32Array.from([0,1,2,2,1,3]),it={id:'article',source:Float32Array.from([0,1,2]),o:{geometry:{userData:{},index:{array:full}}}};
 const group={parts:[{mesh:{it},start:0,i:0,begin:0,count:4}]};
 const before=fittedAdmissionSource({key:'group'},group,'old',true);
 it.o.geometry.userData.garmentPattern=full.slice();it.o.geometry.index.array=Uint32Array.from([0,1,2]);
 assert(sameFittedAdmissionSource(before,fittedAdmissionSource({key:'group'},group,'new')));
 it.o.geometry.userData.garmentPattern[0]=3;
 assert(!sameFittedAdmissionSource(before,fittedAdmissionSource({key:'group'},group,'new')));
});
