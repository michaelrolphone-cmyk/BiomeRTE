"""Storage growth must never train, evict or overwrite a different movement."""
import json
import tempfile
import unittest
from pathlib import Path

import motor
import motor_net
from test_observation import observe
from test_imitation import closeup
from world import World


def fill(w, observed=32, others=16):
    book = w.s.setdefault("motorSkills", {})
    for i in range(observed):
        # Controls with independent signatures. Intentionally no body for
        # these detail-only entries; matching new whole-body demonstrations
        # must not delete or try to copy a candidate with a different kind.
        book[f"dance prior-{i}"] = dict(
            observed=dict(kind="gesture", sources=[f"source-{i}"], views=1,
                          seconds=3., labels=[f"prior-{i}"]),
            runs=0, retries=0, version=1)
    for i in range(others):
        book[f"movement custom-{i}"] = dict(version=1, runs=0, lineage=f"parent-{i}")
    return {k:json.dumps(v,sort_keys=True) for k,v in book.items()}


class MotorRetention(unittest.TestCase):
    def test_new_whole_body_and_detail_survive_restart_without_eviction(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"room.sqlite"
            w=World(path,now=0,silk=True)
            try:
                before=fill(w)
                observe(w)
                closeup(w)
                added=set(w.s["motorSkills"])-set(before)
                self.assertIn("dance moon_jump_routine",added)
                self.assertIn("dance brushdance_expression",added)
                self.assertIsNone(w.s["activity"])
                count=len(w.s["motorSkills"])
                self.assertGreater(count,48)
                for k,serialized in before.items():
                    self.assertEqual(json.dumps(w.s["motorSkills"][k],sort_keys=True),serialized)
            finally:
                w.db.close()
            w=World(path,now=12,silk=True)
            try:
                self.assertEqual(len(w.s["motorSkills"]),count)
                self.assertTrue(all(w.s["motorSkills"][k]["runs"]==0 for k in added))
                self.assertTrue(before.keys()<=w.s["motorSkills"].keys())
            finally:
                w.db.close()

    def test_first_practice_does_not_replace_a_previous_movement(self):
        w=World(":memory:",now=0,silk=True)
        self.addCleanup(w.db.close)
        before=fill(w)
        rows={str(i):[i/23,[0.]*motor_net.SENSORS,[0.,0.,0.,1.]*17+[0.,.84,0.],1.] for i in range(24)}
        m=dict(name="movement new",rows=rows,seen={str(i):True for i in range(24)},
               dress=False,costs=[0.],retries=0,eyes=0)
        motor.finish(w.s,{"motor":m},None)
        self.assertEqual(w.s["lastPractice"]["status"],"trained")
        self.assertTrue(before.keys()<=w.s["motorSkills"].keys())
        self.assertIn("movement new",w.s["motorSkills"])

    def test_full_library_accepts_rig_enrollment_and_keeps_prior_weights(self):
        w=World(":memory:",now=0,silk=True)
        self.addCleanup(w.db.close)
        before=fill(w,others=22)
        net=motor_net.train([[p/24,[0.]*8,[0.,0.,0.,1.]*17+[0.,.84,0.],1.] for p in range(25)])
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"enrolled.json"
            path.write_text(json.dumps(dict(rig="test-rig",skills={
                k:dict(net=net,cost=.1) for k in ("dance Steps","dance Dance")})))
            motor.enroll(w,path,"test-rig")
        self.assertTrue(before.keys()<=w.s["motorSkills"].keys())
        for k in ("dance Steps","dance Dance"):
            self.assertEqual(w.s["motorSkills"][k]["nets"]["body"]["weights"],net["weights"])

    def test_all_distinct_source_ids_preserved_on_reobservation(self):
        w=World(":memory:",now=0,silk=True)
        self.addCleanup(w.db.close)
        observe(w)
        k="dance moon_jump_routine"
        prior=[f"provenance-{i}" for i in range(15)]
        w.s["motorSkills"][k]["observed"]["sources"]=prior[:]
        observe(w,source="last")
        self.assertEqual(w.s["motorSkills"][k]["observed"]["sources"],prior+["last"])
