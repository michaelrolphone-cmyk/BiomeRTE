import test from 'node:test';import assert from 'node:assert/strict';import {BufferGeometry,Float32BufferAttribute} from 'three';
import {installRefinedRenderAttributes} from '../web/textile_refined_render.js';
const fixture=()=>{const g=new BufferGeometry();g.setAttribute('position',new Float32BufferAttribute([0,0,0,1,0,0,0,1,0],3));g.setAttribute('uv',new Float32BufferAttribute([0,0,1,0,0,1],2));return g;};
test('refined render UV is actual material fraction and unused slot restores',()=>{
 const g=fixture(),uv=g.attributes.uv,restore=installRefinedRenderAttributes(g,[{i:2,edge:[0,1],t:.25}],3);assert.deepEqual(Array.from(uv.array.slice(4)),[.25,0]);restore();assert.deepEqual(Array.from(uv.array.slice(4)),[0,1]);
});
test('additional display nodes expand live buffers and preserve source attributes for restore',()=>{
 const g=fixture(),p=g.attributes.position,uv=g.attributes.uv,restore=installRefinedRenderAttributes(g,[{i:3,edge:[0,1],t:.75}],4);assert.equal(g.attributes.position.count,4);assert.deepEqual(Array.from(g.attributes.uv.array.slice(6)),[.75,0]);restore();assert.equal(g.attributes.position,p);assert.equal(g.attributes.uv,uv);
});
