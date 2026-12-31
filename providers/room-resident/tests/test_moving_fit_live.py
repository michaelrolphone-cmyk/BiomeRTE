"""Optional dressed-rig integration check. Run with PORTRAIT_PACK pointing to portrait.gz.

Only the installed model is read. Each scenario owns a temporary World and a
fresh Node solver. No live room, camera, phone or inference service is used.
"""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import appearance
from world import World


# Exchange numbers only. Track the same solver particle relative to its
# supporting joint so a bobbing walk cannot count as lifting the cloth.
RIG = r"""
import {createInterface} from 'node:readline';
import {Scene, Vector3} from 'three';
import {loadRig} from './train_movement.mjs';
import {buildBody} from './web/body.js';
import {pinchSteps} from './web/fit.js';

const {gltf,kit,physics}=await loadRig(process.env.PORTRAIT_PACK);
const body=buildBody(new Scene());
let sim,previous;
class Measured extends kit.Mechanics{
  constructor(...args){super(...args);sim=this}
}
await body.loadPortrait(gltf,physics,{...kit,Mechanics:Measured});
for await(const line of createInterface({input:process.stdin})){
  const state=JSON.parse(line),contacts=[];
  for(const s of [...pinchSteps(previous,state),state]){
    body.update(s,s.clock);
    const motion=s.fitMotion;
    if(!motion)continue;
    const side=motion.fitHand,c=sim.contact15,hit=c.holds[side];
    if(c.intent[side]==null||!hit)continue;
    const p=c.live.get(hit.id).p;
    const point=new Vector3().fromArray(p,hit.k).multiplyScalar(.0024);
    const joint=motion.target==='waist'?sim.joints.Pelvis:sim.joints.Chest;
    joint.worldToLocal(sim.root.localToWorld(point));
    contacts.push([hit.id,hit.k,Math.round(1000*point.y)]);
  }
  previous=state;
  const cloth=body.clothingFit(),hair=body.hairFit();
  const released=!sim.contact15.holds.L&&!sim.contact15.holds.R;
  console.log(JSON.stringify({cloth,hair,contacts,released}));
}
"""


@unittest.skipUnless(os.environ.get('PORTRAIT_PACK'), 'requires installed portrait pack')
class MovingFit(unittest.TestCase):
    def test_waistband(self):
        self.check_reach('Pink', 'waist', [42, 0], 'pants')

    def test_shoulder(self):
        self.check_reach('Ivory', 'left_strap', [36, -18], 'tops')

    def check_reach(self, outfit, target, preference, garment):
        with tempfile.TemporaryDirectory() as root:
            world = World(Path(root)/'room.sqlite', 0, silk=True)
            try:
                with subprocess.Popen(['node', '--input-type=module', '-e', RIG],
                                      cwd=Path(__file__).resolve().parents[1],
                                      stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                      stderr=subprocess.DEVNULL, text=True) as rig:
                    try:
                        self.walk(world, rig, outfit, target, preference, garment)
                    finally:
                        rig.stdin.close()
            finally:
                world.db.close()

    def walk(self, world, rig, outfit, target, preference, garment):
        world.s.update(x=1.92, z=-1.4, yaw=0, outfit=outfit, hair='HairLoose')
        reach = []
        heights = {}
        for i in range(90):
            now = i/10
            world.tick(now)
            if i == 30:
                # Change only this test world's preferred fit after warm-up.
                # The solver supplies every measurement. No grip is requested.
                world.s['fitPreferences'] = {outfit: {target: preference}}
                walking = world.begin(dict(action='walk', target='window'), now)
                end = now + world.s['activity']['duration']
            state = world.snapshot(now)
            rig.stdin.write(json.dumps(state)+'\n')
            rig.stdin.flush()
            line = rig.stdout.readline()
            self.assertTrue(line, 'Installed portrait could not be solved in Node')
            sample = json.loads(line)
            if not sample['cloth']:
                self.assertLess(i, 10, 'Lost cloth feedback')
                continue
            reading = dict(sample['cloth'], clock=state['clock'], actionId=state['actionId'],
                           revision=state['roomRevision'], outfit=outfit, hair=sample['hair'])
            self.assertTrue(appearance.receive(world, reading, now))
            self.assertEqual(world.fit.clock, state['clock'])
            world.comfort_turn(now)
            if state.get('fitMotion'):
                self.assertEqual(state['actionId'], walking)
                self.assertEqual(state['action'], 'walk')
                self.assertEqual(state['fitMotion']['target'], target)
                self.assertTrue(state['moving'])
                reach.append(state['distance'])
                for group, index, y in sample['contacts']:
                    if group == garment:
                        heights.setdefault(index, []).append(y)
            if world.fit.history:
                break
        self.assertTrue(world.fit.history, 'No completed adjustment during the walk')
        record, = world.fit.history
        self.assertEqual((record['activity'], record['target']), ('walk', target))
        self.assertTrue(record['gripped'] and sample['released'])
        self.assertTrue(heights, 'The active hand missed the intended garment')
        lift = max(max(ys)-ys[0] for ys in heights.values())
        self.assertGreater(lift, 5)
        self.assertTrue(all(y > x for x, y in zip(reach, reach[1:])))
        self.assertGreater(reach[-1]-reach[0], 1.)
        self.assertEqual(world.appearance(now)['hairFit']['status'], 'measured')
        world.tick(end+.001)
        self.assertEqual(world.s['lastOutcome'], dict(id=walking, action='walk', ok=True))
        print(f"{target} walk={reach[-1]-reach[0]:.2f}m lift={lift}mm "
              f"error={record['before']}->{record['after']}mm {record['result']} "
              f"cloth={world.fit_samples} hair={world.hair_samples}", flush=True)
        self.assertIn(record['result'], ('comfortable', 'improved'))


if __name__ == '__main__':
    unittest.main()
