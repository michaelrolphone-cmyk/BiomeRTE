"""Synthetic evidence for the read-only historical audit, not model skill tests."""
import gzip
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

import model_log
import resident_experience as history
from benchmarks import cognition_history as audit


class HistoryAudit(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'private #1.sqlite'
        self.db = sqlite3.connect(self.path)
        self.addCleanup(self.db.close)
        model_log.init(self.db)
        self.db.execute('CREATE TABLE resident_experience_events(seq INTEGER PRIMARY KEY,identity TEXT UNIQUE,body TEXT)')

    def event(self, at, kind, **fields):
        history.put(self.db, dict(kind=kind, at=at, **fields))

    def report(self, **options):
        self.db.commit()
        before = self.path.read_bytes()
        result = audit.audit(self.path, 10, 20, **options)
        self.assertEqual(before, self.path.read_bytes())
        self.assertNotIn('private', json.dumps(result))
        return result

    def test_boise_and_missing_database(self):
        self.assertEqual(audit.timestamp('2026-12-26T20:00'), audit.timestamp('2026-12-27T03:00+00:00'))
        self.assertEqual(audit.timestamp('2026-12-27T00:00'), audit.timestamp('2026-12-27T07:00+00:00'))
        absent = self.path.parent / 'nonexistent'
        with self.assertRaises(sqlite3.OperationalError):
            audit.audit(absent, 10, 20)
        self.assertFalse(absent.exists())
        with self.assertRaises(ValueError):
            audit.audit(self.path, 20, 10)

    def test_identity_join_and_boundaries(self):
        self.event(9, 'decision and dispatch result', source='resident SenseNova', outcome='started', operation='prior')
        self.event(10, 'resident physical goal', goalId='private', intent='Private Task')
        self.event(11, 'action result', goalId='old', operation='prior', action='walk', executed=True)
        self.event(12, 'resident physical goal', goalId='next', intent='Private   task')
        self.event(12.1, 'physical selection', status='goal-reported-complete')
        self.event(12.2, 'physical selection', status='no-action-selected')
        self.event(12.3, 'physical selection', status='not-started')
        for i, x in enumerate((100, 107, 107, 120)):
            self.event(13 + i, 'action result', goalId='next', operation='op'+str(i), action='phone',
                       target='tap', parameters=dict(x=x, y=120), confidence='input accepted', executed=True)
        self.event(16.1, 'action result', operation='unknown', action='phone', goalId='next', executed=None)
        self.event(16.2, 'action result', operation='other', action='phone', executed=True)
        for op in ('op0', 'op1', 'other'):
            self.event(17, 'device observation', operation=op, after={'package':'org.private'},
                       receiptAt=16.9 if op != 'op1' else 18, confidence='observed change')
        self.event(17.1, 'device observation', operation='op2', confidence='unknown')
        self.event(18, 'decision and dispatch result', source='resident SenseNova', outcome='started', operation='unresolved')
        self.event(19, 'resident physical goal', goalId='next', intent='Adapt')
        self.event(20, 'resident physical goal', goalId='excluded', intent='Private Task')
        r = self.report(span=7, package='org.private')['journal']
        self.assertEqual((r['goalUpdates'], r['distinctGoalIds'], r['repeatedGoalText']), (3, 2, 1))
        self.assertEqual((r['updatesDuringKnownOperation'], r['startsWithoutRetainedResult']), (1, 1))
        self.assertEqual((r['completionReports'], r['noAction'], r['selectionRejected']), (1, 1, 1))
        self.assertEqual((r['delegatedResults'], r['executed'], r['phoneExecuted']), (6, 5, 4))
        self.assertEqual((r['deviceObservations'], r['withPackage'], r['requestedPackageMatches']), (4, 3, 3))
        self.assertEqual(r['phoneOpsWithCorrelatedChange'], 1)
        self.assertIsNone(r['goalAchievement'])
        self.assertEqual(r['largestTapGoal'], dict(taps=4, coordinates=4, exactRepeats=1, squareSpan1000=7, insideDensestSquare=3))

    def test_observed_http_overlap_and_missing_token_counts(self):
        ctx = dict(novaGoal={'id':'private', 'goal':'private', 'inFlight':'private', 'latest':{'status':'private'}},
                   learnedSkills=['private'], spatialAttention={'regions':[{'private':True}]},
                   availableInferenceSlots=4, thoughtLaneId='private', thinkingDepth='deep')
        req = dict(messages=[dict(content=[dict(type='text', text=json.dumps(ctx))])], thinking_budget_tokens=120)
        rsp = dict(choices=[dict(message=dict(content=json.dumps(dict(novaGoal={'goal':'private'}))))],
                   usage=dict(prompt_tokens=950, completion_tokens=80, completion_tokens_details=dict(reasoning_tokens=0)))
        for at, ms in ((8, 5000), (10, 3000), (13, 6000), (15, None), (20, 100)):
            self.db.execute('INSERT INTO model_calls(started,kind,elapsed,request,response) VALUES(?,?,?,?,?)',
                            (at, 'resident_decision', ms, gzip.compress(json.dumps(req).encode()), json.dumps(rsp) if at == 10 else None))
        self.db.execute('INSERT INTO resident_call_metrics VALUES(?,?)',
                        (2, json.dumps(dict(requested=200, allocated=120, projectedBytes=dict(novaGoal=50, private=100)))))
        r = self.report()['quinn']
        self.assertEqual(r['peakKnownHttpOverlap'], 2)
        lane, = r['lanes']
        self.assertEqual((lane['calls'], lane['goalVisible'], lane['skillsVisible'], lane['goalProposed']), (3, 3, 3, 1))
        self.assertEqual((lane['proposedWhileBusy'], lane['sameGoalProposed'], lane['goalFeedback']), (1, 1, 3))
        self.assertEqual(lane['projectedBytesTop'], {'novaGoal':50})
        m = lane['metrics']
        self.assertEqual(m['ms'], [2, 3000, 4500, 6000])
        self.assertEqual(m['requested'], [1, 200, 200, 200])
        self.assertEqual(m['allocated'], [1, 120, 120, 120])
        self.assertEqual(m['wireReasoning'], [3, 120, 120, 120])
        self.assertEqual(m['reasoningTokens'], [1, 0, 0, 0])
        self.assertIsNone(m['outputLimit'])

    def test_old_schema_and_provider_receipts(self):
        self.db.execute('DROP TABLE resident_call_metrics')
        self.db.execute("INSERT INTO model_calls(started,kind,request,response) VALUES(15,'resident_decision','bad','bad')")
        receipts = self.path.parent / 'private' / 'inference-receipts'
        receipts.mkdir(parents=True)
        for i in (15, 20):
            (receipts / f'{i}.json').write_text(json.dumps(dict(stage='controller-transport', startedAt=i, status='complete',
                elapsedSeconds=1.5, worker=dict(wallSeconds=1), usage=dict(input_tokens=2048))))
        r = self.report(runs=self.path.parent)
        lane, = r['quinn']['lanes']
        self.assertEqual((lane['calls'], lane['decoded'], lane['replyDecoded']), (1, 0, 0))
        self.assertIsNone(lane['metrics']['inputTokens'])
        nova = r['senseNovaAllUses']
        self.assertEqual(nova['controllerCalls'], 1)
        self.assertEqual(nova['metrics']['input_tokens'], [1, 2048, 2048, 2048])
        self.assertIsNone(nova['metrics']['output_tokens'])

    def test_empty_coverage_is_unknown(self):
        self.db.execute('DROP TABLE resident_experience_events')
        r = self.report(runs=self.path.parent / 'missing')
        self.assertIsNone(r['senseNovaAllUses'])
        self.assertIsNone(r['journal'])
        self.assertEqual(r['quinn']['retainedStarts'], [None, None])
        self.assertIsNone(r['quinn']['peakKnownHttpOverlap'])


if __name__ == '__main__':
    unittest.main()
