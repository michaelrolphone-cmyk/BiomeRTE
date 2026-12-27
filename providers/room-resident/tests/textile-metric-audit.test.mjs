import test from 'node:test';import assert from 'node:assert/strict';import {Vector3} from 'three';import {authoredPiece} from '../web/wardrobe_textiles.js';import {constraints} from '../web/textile_physics.js';import {PRESETS} from '../web/textile_presets.js';import {intrinsicMetricAudit} from '../web/textile_metric_audit.js';
const V=(...x)=>new Vector3(...x);
test('audit distinguishes exact original rest from actual material strain and attributes real energy',()=>{
 const a=authoredPiece('a',PRESETS.cotton,[V(0,0,0),V(.01,0,0),V(0,.01,0)],{uv:[[0,0],[1,0],[0,1]],faces:[[0,1,2]]}).m,s=constraints(a);
 const rest=intrinsicMetricAudit(s,()=> 'authored');assert.ok(rest.totalJ<1e-20);assert.ok(rest.restResidual.max<1e-12);
 a.p[1].x*=2;const posed=intrinsicMetricAudit(s,()=> 'authored');assert.ok(posed.totalJ>0);assert.ok(Math.abs(posed.stretch.max-2)<1e-12);assert.equal(posed.totals.authored.count,1);
});
