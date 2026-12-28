import dataclasses
import json
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import time

from benchmarks.execution_calibrate import measured, migration_cost, publish
from execution_service import Supervisor


class Calibration(unittest.TestCase):
    def setUp(self):
        self.device={'name':'NVIDIA adapter'}
        self.remote=SimpleNamespace(key='gpu',device=self.device,host=SimpleNamespace(row={'deadline':time.time()+500}))
        self.source='a'*64
        self.origin='b'*64
        self.workload='c'*64
        self.row=dict(ready=True,handoff=True,source_sha256=self.source,scene_sha256=self.origin,
                      command='admitted',action_outcomes=1,effect_ok=True,wall_s=10,accepted_sim_s=1,
                      first_frame_ms=500,distinct_frames=5,primary_samples=1,primary_p95_ms=92,
                      input_ms=20,sensory_ms=31,renderer='ANGLE NVIDIA adapter',
                      hardware=dict(gpu_process_pid=33,device=self.device,source_sha256=self.source),
                      primary_validation=dict(ok=True,validated_answers=1,body_aligned=True,tactile_aligned=True),
                      solver=dict(deviceIntervals=15,cpuFallbacks=0))
    def trial(self,rows,target=None):
        return measured(rows,self.source,self.origin,self.workload,target)

    def test_missing_evidence_or_cpu_fallback_does_not_promote(self):
        for changes in (dict(primary_validation={}),dict(action_outcomes=0),dict(effect_ok=False),
                        dict(accepted_sim_s=0),dict(hardware={}),dict(input_ms=None),
                        dict(scene_sha256='d'*64),dict(solver=dict(deviceIntervals=5,cpuFallbacks=1))):
            with self.subTest(changes=changes),self.assertRaises(RuntimeError):
                self.trial([self.row,dict(self.row,**changes)],self.remote)
        m=self.trial([self.row,dict(self.row,primary_p95_ms=105)],self.remote)
        self.assertEqual(m.primary_p95_ms,105)
        self.assertEqual(m.accepted_sim_s,2)
        self.assertEqual(m.distinct_frames,10)

    def test_migration_uses_real_drain_and_reopen_and_rejects_wrong_parent(self):
        def head(n):
            return dict(sequence=n,sha256=str(n)*64,clock=n/30)
        legs=[dict(leg=leg,epoch=i+1,loaded=head(i),end=head(i+1),drain_ms=300,load_ms=480,
                   accepted_delta_at_least=1,detected=leg=='loss',unresolved=0)
              for i,leg in enumerate(('origin','outbound','return','loss','recovery'))]
        self.assertEqual(migration_cost(legs),1560)
        legs[-1]['loaded']['sha256']='old'
        with self.assertRaises(RuntimeError):
            migration_cost(legs)

    def test_owner_binds_real_selection_to_scene_catalog_and_preflight_before_drain(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            release=root/'release.json'
            release.write_text(json.dumps(dict(bundle='version')))
            d=SimpleNamespace(source=self.source,root=root,settings=None)
            scene=['resident','outfit']
            s=Supervisor(d,root,root/'trials.json',threading.Event(),scene=lambda:tuple(scene))
            local=dataclasses.asdict(self.trial([self.row]))
            other=dataclasses.asdict(self.trial([dict(self.row,accepted_sim_s=3)],self.remote))
            publish(s.trials,dict(portrait=scene[0],outfit=scene[1],local=local,remote={'gpu':other},
                                  bundle='version',horizon_s=90))
            with patch('execution_service.discover',return_value=[self.remote]), \
                    patch('execution_cuda.configuration'),patch('execution_cuda.prepare') as preflight:
                self.assertIs(s.choose(),self.remote)
                self.assertTrue(s.retained())
                scene[1]='changed'
                self.assertFalse(s.retained())
                self.assertIsNone(s.choose())
                scene[1]='outfit'
                release.write_text(json.dumps(dict(bundle='other')))
                self.assertFalse(s.retained())
                self.assertIsNone(s.choose())
                preflight.assert_called_once()
                s.trials.unlink()
                self.assertFalse(s.retained())
