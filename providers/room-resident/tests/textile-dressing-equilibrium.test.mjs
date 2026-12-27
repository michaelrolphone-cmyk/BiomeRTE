import test from 'node:test';import assert from 'node:assert/strict';import {Vector3} from 'three';
import {authoredPiece} from '../web/wardrobe_textiles.js';
import {constraints,invalidate} from '../web/textile_physics.js';
import {PRESETS} from '../web/textile_presets.js';
import {connectedMaterialMetric,connectedMaterialPotential} from '../web/textile_global_step.js';
import {restrictedDressingMetric} from '../web/textile_dressing_equilibrium.js';
const V=(...x)=>new Vector3(...x);
test('quasistatic dressing tangent uses actual constitutive potential and no inertia or velocity gradient',()=>{
 const m=authoredPiece('panel',PRESETS.cotton,[V(0,.01,0),V(.03,.01,0),V(0,.01,.03)],{faces:[[0,1,2]],uv:[[0,0],[1,0],[0,1]]}).m;
 m.integration={shell:'coupled-implicit'};invalidate(m);const s=constraints(m),dt=1/45;
 m.p[1].x=.045;m.prev[1].x=-.02;
 const k=()=>3000,measure=()=>connectedMaterialPotential([s],[],dt,k),metric=connectedMaterialMetric([s],[],dt,k,{quasistatic:true});
 const eps=1e-8,old=m.p[1].x;m.p[1].x=old+eps;const plus=measure();m.p[1].x=old-eps;const minus=measure();m.p[1].x=old;
 const physicalGradient=(plus-minus)/(2*eps);assert.ok(Math.abs(metric.gradient[3]/(dt*dt)-physicalGradient)<Math.abs(physicalGradient)*1e-5);
 m.prev[1].x=.08;const changed=connectedMaterialMetric([s],[],dt,k,{quasistatic:true});assert.deepEqual(changed.gradient,metric.gradient);
 const q=restrictedDressingMetric(metric,[],new Set([1]));assert.deepEqual(q.metric.gradient,metric.gradient.slice(3,6));assert.deepEqual([...q.expand([1,2,3])],[0,0,0,1,2,3,0,0,0]);
});
