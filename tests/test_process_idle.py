"""Regression coverage for automatic ticks under a large sleeping backlog."""
import tempfile
import unittest
from unittest.mock import patch

from biomerte import process_idle
from biomerte.app import Application, initialize
from biomerte.store import Records, uid


class IdleTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        initialize(root.name)
        self.app = Application(root.name)
        self.store = self.app.stores['site']
        self.store.bind_writer()
        self.addCleanup(self.store.unbind_writer)

    def call(self, op, **args):
        return self.app.call(op, args, uid(), 'site')

    def settle(self):
        for _ in range(10):
            if not self.app.tick('site'):
                return
        self.fail('did not settle')

    def waiting(self):
        for name, node in [('child', dict(type='human')), ('parent', dict(type='call', process='child'))]:
            self.call('process.publish', name=name, graph=dict(inputs={}, outputs={}, start='work',
                      nodes={'work': dict(node, next='end'), 'end': dict(type='end')}))
        parent = self.call('process.start', name='parent', inputs={})
        self.settle()
        wait = self.call('process.waits')[0]
        return parent['id'], wait

    def test_warm_tick_skips_payloads_and_wakes_entire_chain(self):
        parent, wait = self.waiting()
        original = Records.get
        reads = []

        def track(tx, kind, key, default=None):
            if kind == 'runs':
                reads.append(key)
            return original(tx, kind, key, default)

        with patch.object(Records, 'get', track):
            self.assertEqual(self.app.tick('site'), 0)
        self.assertNotIn(parent, reads)
        self.assertNotIn(wait['run'], reads)
        self.call('process.answer', wait=wait['id'], answer={})
        self.settle()
        self.assertEqual(self.call('process.get', run=parent)['state'], 'completed')

    def test_change_on_another_connection(self):
        parent, wait = self.waiting()
        db = self.store.connect()
        try:
            Records(db).put('waits', wait['id'], dict(wait, state='answered', answer={}))
            db.commit()
        finally:
            db.close()
        self.settle()
        self.assertEqual(self.call('process.get', run=parent)['state'], 'completed')

    def test_rollback_then_in_tick_wakeup(self):
        parent, wait = self.waiting()

        def check(tx):
            db = tx.db
            child = tx.need('runs', wait['run'])
            def asleep():
                return db.execute('SELECT 1 FROM sleeping_runs WHERE run=?', (parent,)).fetchone()
            self.assertTrue(asleep())
            db.execute('SAVEPOINT test')
            tx.put('runs', child['id'], dict(child, state='completed'))
            self.assertFalse(asleep())
            db.execute('ROLLBACK TO test')
            db.execute('RELEASE test')
            self.assertTrue(asleep())
            tx.changes.clear()
            db.execute('UPDATE records SET value=value WHERE kind=? AND id=?',
                       ('process_versions', tx.need('runs', parent)['rev']))
            self.assertFalse(asleep())
        self.store.execute(check)

    def test_no_cache_for_deadlines_and_parallel_tokens(self):
        def check(tx):
            db = tx.db
            process_idle.prepare(db)
            token = dict(wait='wait', child='child')
            run = dict(id='r', rev='v', tokens=[token], parent='action:1')
            for kind in ('timer', 'signal', 'delegate', 'service'):
                process_idle.remember(db, run, dict(type=kind), token)
            process_idle.remember(db, dict(run, tokens=[token, {}]), dict(type='call'), token)
            self.assertIsNone(db.execute('SELECT * FROM sleeping_runs').fetchone())
        self.store.execute(check)
