"""Independent publication, accepted material and observation clocks."""
import json
import subprocess
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

import articulation
import performance
import room_fabric
import sensenova_manual
import world


class QuiltClock(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Exercise the actual controller, including batching, rollback,
        # checkpoint restore and sleeping. Inject only solver verdicts.
        code = """
import assert from 'node:assert/strict';
import {Group} from 'three';
import catalog from './web/objects.json' with {type:'json'};
import {H,quiltController} from './web/room_fabric.js';
function make(){
  const pivot=new Group();
  pivot.position.fromArray(catalog.quilt.center);
  return quiltController(pivot,catalog,new Map([['quilt',{pivot}]]));
}
let time=100;
Date.now=()=>time*1000;
const state={textiles:{},roomRevision:'base'};
const accept=([m])=>{
  m.contactNodes.mattress=new Set([0]);
  return {checked:true,substeps:128,retries:7};
};
const reject=()=>{throw Object.assign(new RangeError('Unresolved cloth energy'),{detail:{gain:1}})};
const c=make();
c.update(state,null,true,0,accept);
const first=c.read();
const pending=c.updateSteps(state,null,true,1.01*H,function*(){yield;reject();});
assert.equal(pending.next().done,false);
assert.equal(c.pending(),null);
assert.deepEqual(c.materialClock,first.materialClock);
time=105;
assert.ok(pending.next().done);
const failed=c.read();
time=109;
c.update(state,null,true,2.01*H,accept);
const restored=c.read();
let attempts=0;
time=111;
c.update(state,null,true,5.01*H,(...args)=>++attempts===2?reject():accept(...args));
const mixed=c.read();
const d=make();
time=112;
d.update({...state,quiltSurface:mixed},null,true,0,()=>({accepted:false,components:[{ids:['quilt'],accepted:true}]}));
const restart=d.read();
assert.equal(restart.mechanics.accepted,false);
const altered=d.materialClock;
altered.acceptedSteps=300;
assert.deepEqual(d.materialClock,restart.materialClock);
time=114;
let rest;
for(let i=1;i<=12;i++){
  d.update({...state,quiltSurface:mixed},null,true,(i+.01)*H,accept);
  rest=d.read()??rest;
}
assert.ok(rest.settled);
time=444;
d.update({...state,quiltSurface:rest},null,true,100,()=>assert.fail('settled solve'));
assert.equal(d.read(),null);
assert.deepEqual(d.materialClock,rest.materialClock);
console.log(JSON.stringify({first,failed,restored,mixed,restart,rest}));
"""
        cls.packets = json.loads(subprocess.check_output(
            ['node', '--input-type=module', '-e', code], cwd=Path(__file__).resolve().parents[1]))

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'world.db'
        self.w = world.World(self.path, now=100, silk=True)
        self.addCleanup(self.w.db.close)
        self.packets = deepcopy(self.packets)
        for packet in self.packets.values():
            packet['physicalEpoch'] = self.w.s['physicalEpoch']

    def test_rejections_and_skipped_reports_do_not_retime_a_checkpoint(self):
        expected = [(1, 1, 100), (2, 1, 100), (3, 2, 109), (5, 3, 111), (6, 3, 111), (18, 15, 114)]
        for q, (tries, accepted, at) in zip(self.packets.values(), expected, strict=True):
            self.assertTrue(room_fabric.receive(self.w, q))
            read = room_fabric.observe(self.w.s, 500)
            self.assertEqual(read['shapeSequence'], accepted)
            self.assertEqual(read['reportSequence'], q['seq'])
            self.assertEqual(read['materialClock'], dict(attemptedSteps=tries,acceptedSteps=accepted,
                acceptedSeconds=accepted/45,acceptedAt=at,ageSeconds=500-at,rejectedSteps=tries-accepted,
                settled=q['settled'],lastAttemptAccepted=q['mechanics']['accepted']))
            self.assertEqual(read['status'], 'measured' if q['settled'] else 'last measured')
        self.assertEqual(self.packets['first']['dynamics'], self.packets['failed']['dynamics'])
        self.assertEqual(sensenova_manual.facts(self.w, 599)['objects']['quilt']['fabric']['status'], 'measured')
        with self.w.db:
            self.w.persist()
        w = world.World(self.path, now=600, silk=True)
        self.addCleanup(w.db.close)
        facts = sensenova_manual.facts(w, 600)['objects']['quilt']['fabric']
        # Restart creates a new physical epoch awaiting its own current-state receipt.
        self.assertEqual(facts['status'], 'last measured')
        self.assertTrue(facts['materialClock']['settled'])
        self.assertEqual(facts['materialClock']['ageSeconds'], 486)
        w.s['roomRevision'] = 'new-world'
        self.assertEqual(room_fabric.observe(w.s)['status'], 'last measured')

    def test_bad_clock_or_unaccepted_dynamics_never_replace_state(self):
        self.assertTrue(room_fabric.receive(self.w, self.packets['first']))
        original = self.w.s['quiltSurface']
        for edit in [dict(acceptedSteps=2),dict(acceptedSteps=True),dict(acceptedAt=104),
                     dict(attemptedSteps=1),dict(extra='data'),dict(acceptedAt=float('nan'))]:
            q = deepcopy(self.packets['failed'])
            q['materialClock'].update(edit)
            self.assertFalse(room_fabric.receive(self.w, q))
        for field in ['settled','dynamics','materialClock']:
            q = deepcopy(self.packets['failed'])
            if field == 'settled':
                q[field] = True
            elif field == 'dynamics':
                q[field]['refinementPhase'] = (q[field]['refinementPhase']+1)%4
            else:
                del q[field]
            self.assertFalse(room_fabric.receive(self.w, q))
        self.assertIs(original, self.w.s['quiltSurface'])

    def test_observation_age_alone_is_not_an_action_effect(self):
        self.assertTrue(room_fabric.receive(self.w, self.packets['first']))
        key = '1'*32
        before = sensenova_manual.facts(self.w, 101)
        sensenova_manual.write(self.w, dict(id=key,command='Observe',before=before,status='running'))
        sensenova_manual.record_completion(self.w,dict(id='test',manualRoomCommand=key),125,None)
        receipt = sensenova_manual.read(self.w,key)
        self.assertNotIn('quilt', receipt['changes'].get('objects',{}))
        self.assertEqual(receipt['after']['objects']['quilt']['fabric']['materialClock']['ageSeconds'], 25)

    def test_body_and_material_are_different_samples(self):
        self.assertTrue(room_fabric.receive(self.w, self.packets['first']))
        xyz = [0., 0., 0.]
        surface = dict(id='quilt',centerM=xyz,velocityMps=xyz,peakStrain=xyz,faces=576,nodes=323,
                       thicknessM=.02,massKg=2.13,accepted=True,settled=True,contacts=[],
                       materialClock=self.packets['first']['materialClock'])
        pose = dict(positions={k:xyz for k in ('Pelvis','Head','HandL','HandR','FootL','FootR')},
                    rotations={'Head':[0,0,0,1]},localRotations={},progress=0,localPelvis=xyz,
                    nativeControls={k:[0]*len(v) for k,v in performance.AXES.items()},textileSurfaces=[surface])
        self.assertTrue(articulation.receive(self.w, pose, 120, 1))
        body = articulation.model_view(articulation.observed(self.w, 121))
        self.assertEqual(body['ageSeconds'], 1)
        quilt = body['textileSurfaces']['quilt']
        self.assertEqual(quilt['materialClock']['ageSeconds'], 21)
        self.assertEqual(quilt['status'], 'measured')
        self.assertTrue(room_fabric.receive(self.w, self.packets['failed']))
        newer = articulation.model_view(articulation.observed(self.w, 123))
        self.assertEqual(newer['textileSurfaces']['quilt']['status'], 'last measured')
        self.assertNotIn('materialClock', self.w.articulation_observation['textileContact']['surfaces']['quilt'])
