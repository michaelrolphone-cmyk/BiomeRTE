import json, sys, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
from biomerte.worker import Worker
from biomerte.store import Fault, digest, encode

class Remote:
    site='site'; realm='site'; node='worker'
    def __init__(self):
        self.queue={'fences': [], 'actions': [], 'activations': []}
        self.records={}; self.ack=[]
    def call(self,name,args,rid=None):
        if name=='provider.poll': return self.queue
        if name=='cap.status': return self.records[args['operation']]
        if name=='cap.fenced': self.ack.append(args); return {}
        raise AssertionError(name)

class WorkerRecovery(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.remote=Remote()
        self.w=Worker(str(Path(self.tmp.name)/'worker.sqlite'),self.remote,
                      [{'resource':'terminal','contract':'terminal:1','argv':['/bin/true']}],None)
        self.addCleanup(self.w.db.close)

    def test_compact_publication_uses_original_signed_identity_and_only_downgrades_on_schema_rejection(self):
        action=dict(id='read-operation',contract='terminal:1',inputs={},resource='terminal',
                    provider='worker',generation=4,lease='lease')
        signature=digest([action[k] for k in ('contract','inputs','resource','generation','lease')])
        output={'reading':23}
        self.w.db.execute('INSERT INTO fences VALUES(?,?,?)',('terminal',4,'lease'))
        self.w.db.execute('INSERT INTO actions VALUES(?,?,?,?,?)',
                          (action['id'],signature,'succeeded',encode(output),'terminal'))
        calls=[]
        mode=['unknown']
        def call(name,args,rid=None):
            if name=='provider.claim':
                return dict(action,state='claimed',compact_result_ack=1)
            self.assertEqual(name,'provider.result')
            calls.append((dict(args),rid))
            if 'ack_identity' in args:
                if mode[0]=='unknown':
                    raise Fault('Unknown argument: ack_identity',400)
                if mode[0]=='timeout':
                    raise TimeoutError('reply lost')
                return dict(id=action['id'],state='succeeded',provider='worker',generation=4,
                            compact_result_ack=1,identity_digest=signature,
                            result_digest=digest(output) if mode[0]=='exact' else 'wrong')
            return dict(action,state='succeeded',result=output)
        self.remote.call=call
        with patch.object(self.w,'retire_result',return_value=False) as retire:
            self.w.perform(action)
            first=calls[0][1]
            self.assertEqual(calls[0][0]['ack_identity'],signature)
            self.assertEqual(calls[1][1], first+'-legacy')
            self.assertNotIn('ack_identity',calls[1][0])
            retire.assert_called_once()
            for behavior in ('timeout','bad','exact'):
                retire.reset_mock()
                calls.clear()
                mode[0]=behavior
                if behavior=='timeout':
                    with self.assertRaises(TimeoutError):
                        self.w.perform(action)
                else:
                    self.w.perform(action)
                self.assertEqual([rid for _,rid in calls],[first])
                self.assertEqual(retire.called,behavior=='exact')

    def test_completed_local_fence_wakes_the_next_worker_poll(self):
        from biomerte.worker import ActionPool
        pool = ActionPool(self.w, 1)
        self.addCleanup(pool.executor.shutdown)
        self.assertFalse(pool.fence_completed.is_set())
        pool.dispatch([], [self.fence()])
        self.assertTrue(pool.fence_completed.wait(1))
        self.assertEqual(len(self.remote.ack), 1)
    def uncertain(self, state='uncertain', quiescent=False):
        a=dict(id='old',provider='worker',contract='terminal:1',inputs={'argv':['/bin/true']},
               resource='terminal',guard='slot-a',generation=1,lease='prior',state=state,
               result={'reconciliation':{'quiescent':quiescent}})
        self.remote.records['old']=a
        self.w.db.execute('INSERT INTO actions VALUES(?,?,?,?,?)',
                          ('old',digest([a['contract'],a['inputs'],a['resource'],1,'prior']),
                           'uncertain',encode({'reason':'original uncertainty'}),'slot-a'))
        return a
    def fence(self):
        return dict(id='new',resource='terminal',guard='slot-a',generation=2)
    def test_bad_fence_does_not_block_another_slot(self):
        self.uncertain()
        self.remote.queue={'activations': [],'fences':[self.fence()],
                           'actions':[dict(id='blocked',resource='terminal',guard='slot-a'),
                                      dict(id='independent',resource='terminal',guard='slot-b')]}
        seen=[]; self.w.perform=lambda a: seen.append(a['id'])
        self.w.once()
        self.assertEqual(seen,['independent'])
        self.assertEqual(self.remote.ack,[])
        h=json.loads((Path(self.tmp.name)/'worker-health.json').read_text())
        self.assertEqual(h['state'],'degraded')
        self.assertEqual(h['blocked'][0]['guard'],'slot-a')
    def test_bad_fence_does_not_block_pool_dispatch(self):
        self.uncertain()
        self.remote.queue={'activations':[],'fences':[self.fence()],
                           'actions':[dict(id='independent',resource='terminal',guard='slot-b')]}
        class Pool:
            failures={}
            def dispatch(s,actions,fences=()): s.actions=actions; s.fences=fences; return len(actions)
        pool=Pool();self.w.once(pool)
        self.assertEqual([a['id'] for a in pool.actions],['independent'])
        self.assertEqual(pool.fences,[self.fence()])
    def test_quiescent_reconciliation_repairs_local_ledger_before_fence(self):
        a=self.uncertain('failed',True);self.w.fence(self.fence())
        row=self.w.db.execute("SELECT state,result FROM actions WHERE id='old'").fetchone()
        self.assertEqual(row,('failed',encode(a['result'])))
        self.assertEqual(len(self.remote.ack),1)
        self.assertIsNotNone(self.w.db.execute("SELECT previous_result FROM reconciliations WHERE id='old'").fetchone())
    def test_terminal_without_quiescence_does_not_clear_uncertainty(self):
        self.uncertain('failed',False)
        with self.assertRaises(Fault): self.w.fence(self.fence())
        self.assertEqual(self.remote.ack,[])
    def test_identity_mismatch_does_not_clear_uncertainty(self):
        a=self.uncertain('failed',True);a['inputs']={'argv':['different']}
        with self.assertRaises(Fault):self.w.fence(self.fence())
        self.assertEqual(self.remote.ack,[])
    def test_foreign_provider_does_not_clear_uncertainty(self):
        a=self.uncertain('failed',True);a['provider']='foreign'
        with self.assertRaises(Fault):self.w.fence(self.fence())
    def test_unrelated_failed_action_does_not_abort_sequential_worker(self):
        self.remote.queue['actions']=[dict(id='bad',resource='terminal',guard='slot-a'),
                                      dict(id='good',resource='terminal',guard='slot-b')]
        seen=[]
        def perform(a):
            if a['id']=='bad':raise Fault('Failed item')
            seen.append(a['id'])
        self.w.perform=perform;self.w.once();self.assertEqual(seen,['good'])
    def test_new_action_cannot_bypass_uncertain_slot(self):
        self.uncertain()
        a=dict(id='new-action',resource='terminal',guard='slot-a',generation=1,lease='prior')
        with self.assertRaises(Fault):self.w.perform(a)

    def test_failing_ack_cleanup_keeps_its_receipt_and_allows_later_cleanup(self):
        for operation, code in (('a-failed', 1), ('b-good', 0)):
            signature = digest(operation)
            self.w.db.execute('INSERT INTO actions VALUES(?,?,?,?,?)',
                              (operation, signature, 'succeeded', '{}', 'terminal'))
            self.w.db.execute('INSERT INTO result_retention_eligible VALUES(?,?)', (operation, signature))
            self.w.db.execute('INSERT INTO result_acknowledged VALUES(?)', (operation,))
            argv = [sys.executable, '-c', 'raise SystemExit(' + str(code) + ')']
            self.w.db.execute('INSERT INTO result_cleanup VALUES(?,?,?)', (operation, encode(argv), '{}'))

        with self.assertLogs(level='WARNING'):
            self.w.cleanup_results()
        self.assertEqual([('a-failed',)], self.w.db.execute('SELECT id FROM result_cleanup').fetchall())
        with patch('subprocess.Popen', side_effect=AssertionError('retry before backoff')):
            self.w.cleanup_results('a-failed')
        self.w.db.execute("UPDATE result_retry SET due=0 WHERE id='a-failed'")
        with patch('logging.warning') as warning:
            self.w.cleanup_results()
            warning.assert_not_called()
        self.assertEqual((30,), self.w.db.execute("SELECT delay FROM result_retry WHERE id='a-failed'").fetchone())
        self.assertEqual([('a-failed',), ('b-good',)], self.w.db.execute(
            'SELECT id FROM result_acknowledged ORDER BY id').fetchall())

    def test_concurrent_retirement_preserves_current_result_and_repeated_ack(self):
        operation, signature = 'read', digest('read')
        current = {'frame': 2}
        self.w.db.execute('INSERT INTO actions VALUES(?,?,?,?,?)',
                          (operation, signature, 'succeeded', encode(current), 'camera'))
        self.w.db.execute('INSERT INTO result_retention_eligible VALUES(?,?)', (operation, signature))
        self.assertFalse(self.w.retire_result(operation, signature, 'succeeded', {'frame': 1}))
        self.assertEqual((operation,), self.w.db.execute('SELECT id FROM result_recovery_pending').fetchone())
        self.assertTrue(self.w.retire_result(operation, signature, 'succeeded', current))
        self.assertFalse(self.w.retire_result(operation, signature, 'succeeded', current))
        self.assertEqual([(encode(current),)], list(self.w.db.execute('SELECT result FROM result_debug')))
