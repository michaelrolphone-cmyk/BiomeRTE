"""Regression fixtures for private history aggregation, never model choices."""
import gzip
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

import model_log
import native_motion_evidence
import resident_experience
from benchmarks import cognition_outcomes


class Outcomes(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'private #1.sqlite'
        self.db = sqlite3.connect(self.path)
        self.addCleanup(self.db.close)
        model_log.init(self.db)
        native_motion_evidence.initialize(self.db)
        self.db.execute('CREATE TABLE resident_experience_events(seq INTEGER PRIMARY KEY,identity TEXT UNIQUE,body TEXT)')

    def event(self, at, kind, **fields):
        resident_experience.put(self.db, dict(at=at, kind=kind, **fields))

    def call(self, at, duration, *, proposal=False, valid=True, goal='private'):
        req = dict(messages=[dict(content=json.dumps(dict(novaGoal=dict(id=goal))))])
        reply = dict(operation=dict(action='text', text='private'))
        if proposal:
            reply['novaGoal'] = dict(state='active')
        rsp = dict(choices=[dict(message=dict(content=json.dumps(reply)))])
        self.db.execute("INSERT INTO model_calls(started,kind,elapsed,request,response) VALUES(?,'resident_decision',?,?,?)",
                        (at, duration, gzip.compress(json.dumps(req).encode()), json.dumps(rsp) if valid else 'bad'))

    def report(self):
        self.db.commit()
        before = self.path.read_bytes()
        result = cognition_outcomes.audit(self.path, 10, 20)
        self.assertEqual(before, self.path.read_bytes())
        self.assertNotIn('private', json.dumps(result, allow_nan=False))
        return result

    def test_rejections_and_reports_not_counted_as_dispatched_or_executed(self):
        def reject(at, rev, message, **kwargs):
            self.event(at, 'physical selection', goalId='private', goalRevision=rev, action='grasp_fabric',
                       executed=False, status='not-started', observation='Not executed: ' + message, **kwargs)
        reject(9, 1, 'The left hand is holding the phone')
        reject(10, 2, 'The left hand is holding the phone')
        reject(11, 3, 'The left hand is holding the phone')
        reject(12, 4, 'There is no standing space at that spot')
        reject(13, 4, 'private', physical=dict(approach=dict(status='obstructed')))
        reject(14, 4, 'The left hand is holding the phone', physical=dict(approach=dict(status='unreachable')))
        reject(15, 5, 'private')
        reject(20, 5, 'private')
        self.event(16, 'physical selection', goalId='private', status='goal-reported-complete')
        self.event(17, 'decision and dispatch result', source='resident SenseNova', goalId='private',
                   outcome='started', operation='pending', action='grasp_fabric')
        journal = self.report()['journal']
        self.assertEqual((journal['selectionNotices'], journal['dispatches'], journal['notStarted']), (7, 1, 6))
        self.assertEqual(journal['rejections'], dict(occupiedHand=2, obstructed=2, unreachable=1, other=1))
        self.assertEqual(journal['sameBlockerAndActionAcrossRevisions'], 1)
        self.assertEqual(journal['delegatedFabricGrasps']['executed'], 0)

    def test_missing_grip_is_unknown_and_drift_is_only_aggregated_for_explicit_no_grip(self):
        common = dict(goalId='private', action='grasp_fabric', status='operation-failed',
                      executed=True, confidence='observed failure')
        miss = dict(physical=dict(grip=None, contact='missed', travelM=1.1),
                    fabricContact=dict(last=dict(targetDriftMm=92.4, handToClothMm=72.6, target=[1, 2, 3])))
        self.event(10, 'action result', operation='one', **common, **miss)
        self.event(11, 'action result', operation='two', **common,
                   observation='Measured fabric contact: integration-rejected',
                   fabricContact=dict(last=dict(targetDriftMm=200)))
        self.event(12, 'action result', operation='three', **common, physical=dict(grip=dict(hand='right')))
        self.event(13, 'action result', operation='four', **dict(common, executed=None), **miss)
        self.event(14, 'action result', operation='five', **dict(common, executed=False), **miss)
        self.event(15, 'action result', operation='manual', action='grasp_fabric', **miss)
        for op, ident in [('one', 'one'), ('manual', 'manual'), ('unrelated', 'one')]:
            row = dict(operationId=op, action='grasp_fabric', status='failed', receipt=dict(id=ident, **miss))
            self.db.execute('INSERT INTO native_motion_outcomes VALUES(?,?,?)',
                            (op, 10, native_motion_evidence._pack(row)))
        result = self.report()
        delegated = result['journal']['delegatedFabricGrasps']
        self.assertEqual((delegated['results'], delegated['executed'], delegated['failedAmongExecuted']), (5, 3, 3))
        grip = delegated['executedContact']
        self.assertEqual((grip['noGrip'], grip['gripPresent'], grip['gripUnknown']), (1, 1, 1))
        self.assertEqual((grip['missed'], grip['integrationRejected']), (1, 1))
        self.assertEqual(grip['noGripMetrics']['targetDriftMm'], [1, 92.4, 92.4, 92.4])
        self.assertEqual(grip['noGripMetrics']['handToClothMm'], [1, 72.6, 72.6, 72.6])
        native = result['nativeFabricGraspsAllActors']
        self.assertEqual((native['results'], native['linkedDelegatedResults'], native['invalidNativeRows']), (2, 1, 1))
        self.assertEqual(native['failed'], 2)

    def test_only_intervening_evidence_from_same_goal_or_matching_phone_operation(self):
        self.call(9, 5000)
        self.call(10, 3000, proposal=True)
        self.call(12, 2000, goal='different')
        self.call(14, 3000)
        self.call(15, 4000, valid=False)
        self.call(19, 3000, proposal=True)
        self.call(20, 3000)
        self.event(10, 'physical selection', goalId='private')
        self.event(11, 'device observation', operation='private', receiptAt=9.5)
        self.event(12, 'device observation', operation='another', receiptAt=10)
        self.event(12, 'device observation', operation='private', receiptAt=13)
        self.event(12, 'action result', goalId='unrelated', operation='another', action='phone')
        self.event(9, 'action result', goalId='private', operation='private', action='phone')
        self.event(13, 'physical selection', goalId='private', status='not-started')
        self.event(15, 'resident physical goal', goalId='new', previousGoalId='private')
        self.event(21, 'action result', goalId='private', operation='late', action='walk')
        report = self.report()
        q = report['quinnHttp']
        self.assertEqual((q['calls'], q['decodedPairs'], q['timedPairsWithGoal']), (5, 4, 4))
        self.assertEqual((q['withInterveningEvidence'], q['goalProposalWithInterveningEvidence']), (3, 2))
        self.assertEqual(q['callsByInterveningEvent'],
                         dict(goalEdit=1, selection=1, result=1, deviceEvidence=1, dispatch=0))
        self.assertEqual(q['firstInterveningEventToReplySeconds'], [3, 1, 2, 2])
        self.assertEqual(report['journal']['phoneReceiptToLedgerSeconds'], [2, 1.5, 1.75, 2])

    def test_empty_coverage_and_missing_database(self):
        self.db.execute('DROP TABLE resident_experience_events')
        report = self.report()
        self.assertIsNone(report['journal'])
        self.assertIsNone(report['quinnHttp'])
        self.assertIsNone(report['nativeFabricGraspsAllActors']['linkedDelegatedResults'])
        self.assertIsNone(report['nativeFabricGraspsAllActors']['noGripMetrics']['travelM'])
        absent = self.path.parent / 'nonexistent'
        with self.assertRaises(sqlite3.OperationalError):
            cognition_outcomes.audit(absent, 10, 20)
        self.assertFalse(absent.exists())
        with self.assertRaises(ValueError):
            cognition_outcomes.audit(self.path, 20, 10)


if __name__ == '__main__':
    unittest.main()
