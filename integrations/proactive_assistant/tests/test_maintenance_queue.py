import unittest

import test_delivery as fixture
from biomerte import assistant_backlog, assistant_maintenance_queue as queue, process
from biomerte.api import Context
from biomerte.store import Fault, digest


PROJECT = 'team/project'
PROFILE = {'base_branch': 'main', 'parent': 'maintenance', 'test_dir': 'tests',
           'recipe': {'commands': [['git', 'diff', '--check', 'HEAD'], ['python3', '{regression}']]}}
OUTPUTS = {'delegation_id': 'str', 'decision': 'str', 'candidate_id': 'str', 'revision': 'str',
           'evidence': 'str', 'title': 'str', 'criteria': 'list', 'test_path': 'str'}


class MaintenanceQueue(unittest.TestCase):
    execute = fixture.Delivery.execute
    r = fixture.Delivery.r
    frame = fixture.Delivery.frame
    tearDown = fixture.Delivery.tearDown

    def setUp(self):
        fixture.Delivery.setUp(self)
        self.r()
        self.app.call('assistant.configure', {'definition': dict(fixture.CFG, gitlab_url='https://github.com')}, 'cfg')
        self.app.call('work.create', {'kind': 'workflow', 'id': 'maintenance', 'title': 'Maintenance'}, 'plan')
        self.backlog = self.app.call('assistant.enroll_backlog', {'id': 'r', 'projects': [PROJECT]}, 'backlog')
        self.policy = self.app.call('assistant.enroll_quality', {'id': 'r', 'projects': {PROJECT: PROFILE}}, 'policy')
        graph = {'inputs': {'finding': 'obj'}, 'start': 'verify_finding', 'nodes': {
            'verify_finding': {'type': 'delegate', 'to': 'chatgpt', 'request': 'Independently review this finding',
                               'context': {'$': 'input.finding'}, 'outputs': OUTPUTS, 'next': 'end'},
            'end': {'type': 'end'}}}
        self.app.call('process.publish', {'name': 'assistant.quality_scan', 'graph': graph}, 'workflow')

    def request(self, commit='a'*40, decision='queue', test_path='tests/test_pagination.py', line=12):
        def prepare(tx):
            run = process.new_run(tx, 'assistant.quality_scan', {'finding': {}})
            finding = {'id': digest(run['id']), 'run_id': run['id'], 'cycle_id': 'cycle-' + run['id'],
                       'responsibility_id': 'r', 'policy_revision': self.policy['revision'],
                       'backlog_revision': self.backlog['revision'], 'project': PROJECT, 'base_branch': 'main',
                       'commit': commit, 'category': 'correctness', 'path': 'list.py', 'line': line,
                       'anchor': 'return rows[:limit-1]',
                       'anchor_context': ['def fetch_page(limit):', 'return rows[:limit-1]', ''],
                       'title': 'Omits last row', 'observation': 'Last row is lost',
                       'impact': 'Short pages', 'analysis': 'Caller expects limit rows', 'evidence': []}
            run['tokens'][0]['vars']['input']['finding'] = finding
            tx.put('runs', run['id'], run)
            tx.put('assistant_quality_findings', finding['id'], finding)
            process.tick(tx, self.ctx)
            return finding
        finding = self.execute(prepare)
        wait = self.app.call('process.waits', {'run': finding['run_id']})[0]['id']
        frame = {'finding_id': finding['id'], 'review_context': finding, 'responsibility_id': 'r',
                 'cycle_id': finding['cycle_id'], 'owner_epoch': 1}
        review = {'delegation_id': wait, 'decision': decision, 'candidate_id': finding['id'],
                  'revision': commit, 'evidence': 'The caller passes the requested count unchanged. '
                  'The exclusive slice end removes one requested item.',
                  'title': 'Return all requested page rows', 'criteria': ['A full page has the requested row count'],
                  'test_path': test_path}
        return frame, review

    def answer(self, review, ctx=None):
        ctx = ctx or self.ctx
        wait = review['delegation_id']
        self.execute(lambda tx: process.delegation_claim(tx, ctx, wait, 'reviewer'))
        self.execute(lambda tx: process.delegation_complete(tx, ctx, wait, 'reviewer', result=review))

    def record(self, frame, review, ctx=None):
        ctx = ctx or self.ctx
        ctx.workflow = {'name': 'assistant.quality_scan', 'run_id': frame['review_context']['run_id']}
        return self.execute(lambda tx: queue.record_decision(tx, ctx, frame, review, 'r'))

    def test_signed_pinned_claimable_work_and_dedup_across_restarts_and_commits(self):
        frame, review = self.request()
        self.answer(review)
        receipt = self.record(frame, review)
        self.assertEqual(receipt['state'], 'queued')
        self.assertEqual(self.record(frame, review), receipt)
        item = self.execute(lambda tx: tx.need('work', receipt['task_id']))
        self.assertEqual((item['kind'], item['state'], item['assigned'], item['parent']),
                         ('task', 'open', 'r', 'maintenance'))
        self.assertEqual(item['criteria'], review['criteria'])
        self.assertEqual(len(item['context']), 2)
        revision = self.execute(lambda tx: assistant_backlog.input_revision(tx, self.backlog, item))
        self.assertEqual(revision['author'], self.policy['owner'])
        self.assertEqual(revision['rev'], receipt['input_revision'])
        body = revision['body']
        self.execute(lambda tx: assistant_backlog.validate_input(tx, self.backlog, item, body))
        self.assertIn('list.py:12', body['goal']['description'])
        self.assertEqual(body['build_test_recipe']['commands'][-1], ['python3', review['test_path']])
        pr = body['git_mcp_request']['arguments']
        self.assertEqual((pr['base'], pr['head'], pr['draft']), ('main', 'biome/'+item['id'], True))
        self.assertEqual(body['source_request']['base_commit'], review['revision'])
        evidence_rev = item['context'][1].split('@')[1]
        evidence = self.execute(lambda tx: tx.need('revisions', evidence_rev))
        self.assertEqual(evidence['body']['decision'], review)
        self.assertEqual(revision['links'], item['context'][1:])
        self.app = fixture.Application(self.tmp.name)
        self.ctx = Context(self.app)
        self.tx = self.app.stores['site']
        second, result = self.request('b'*40, line=15)
        self.answer(result)
        duplicate = self.record(second, result)
        self.assertEqual((duplicate['state'], duplicate['task_id']), ('duplicate', item['id']))
        self.assertEqual(len(self.app.call('work.list', {'kind': 'task'})), 1)

    def test_review_requires_real_answer_from_enrolled_chatgpt_or_operator_on_same_request(self):
        frame, review = self.request()
        with self.assertRaises(Fault):
            self.record(frame, review)
        self.answer(review)
        for fake in (dict(review, decision='dismiss'), dict(review, revision='b'*40)):
            with self.assertRaises(Fault):
                self.record(frame, fake)
        false_frame = dict(frame, review_context=dict(frame['review_context'], impact='invented'))
        with self.assertRaises(Fault):
            self.record(false_frame, review)
        wrong, other = self.request()
        self.answer(other, Context(self.app, 'unrelated-provider', permissions=['delegation.claim']))
        with self.assertRaises(Fault):
            self.record(wrong, other)
        with self.assertRaises(Fault):
            self.record(wrong, review)
        self.assertFalse(self.app.call('work.list', {'kind': 'task'}))

    def test_scoped_chatgpt_worker_can_direct_queue(self):
        scope = ['delegation.target:chatgpt', 'delegation.worker.claim', 'delegation.worker.complete']
        worker = Context(self.app, 'review-worker', permissions=scope)
        self.execute(lambda tx: tx.put('peers', worker.actor, {'enabled': True, 'scopes': scope}))
        frame, review = self.request()
        wait = review['delegation_id']
        self.execute(lambda tx: process.worker_claim(tx, worker, wait, 'reviewer'))
        self.execute(lambda tx: process.worker_complete(tx, worker, wait, 'reviewer', result=review))
        self.assertEqual(self.record(frame, review)['state'], 'queued')

    def test_only_pinned_chatgpt_gateway_can_decide_with_owner_alias(self):
        gateways = ['chatgpt-operator', 'other-operator']
        self.app.controller_runtime = {'service_id': 'test'}
        self.app.controller_operator_actors = frozenset(gateways)
        self.app.controller_actor_aliases = {actor: 'admin' for actor in gateways}
        self.execute(lambda tx: [tx.put('peers', actor, {'enabled': True}) for actor in gateways])
        with self.assertRaises(Fault):
            self.execute(lambda tx: queue.enroll(tx, self.ctx, 'r', {PROJECT: PROFILE}, 'unknown-gateway'))
        self.policy = self.execute(lambda tx: queue.enroll(tx, self.ctx, 'r', {PROJECT: PROFILE}, gateways[0]))
        gateway = Context(self.app)
        gateway.authenticated_actor = gateways[1]
        frame, review = self.request()
        self.answer(review, gateway)
        with self.assertRaises(Fault):
            self.record(frame, review)
        self.assertFalse(self.execute(lambda tx: tx.rows('assistant_quality_queue')))
        gateway.authenticated_actor = gateways[0]
        frame, review = self.request()
        self.answer(review, gateway)
        self.assertEqual(self.record(frame, review)['state'], 'queued')

    def test_dismissal_and_insufficiency_never_enqueue_and_changed_revision_can_return(self):
        for i, decision in enumerate(['dismiss', 'insufficient']):
            frame, review = self.request(str(i)*40, decision=decision, test_path='')
            self.answer(review)
            self.assertEqual(self.record(frame, review)['state'], decision)
            finding = frame['review_context']
            self.assertTrue(self.execute(lambda tx: queue.review_history(tx, finding)))
            self.assertFalse(self.execute(lambda tx: queue.review_history(tx, dict(finding, commit='f'*40))))
        self.assertFalse(self.app.call('work.list', {'kind': 'task'}))

    def test_same_anchor_in_different_function_is_a_distinct_finding(self):
        frame, review = self.request()
        self.answer(review)
        self.record(frame, review)
        finding = frame['review_context']
        other = dict(finding, anchor_context=['def list_users(limit):', finding['anchor'], ''])
        self.assertIsNone(self.execute(lambda tx: queue.review_history(tx, other)))
        self.assertNotEqual(queue.fingerprint(finding), queue.fingerprint(other))

    def test_changed_policy_invalidates_pending_finding(self):
        frame, review = self.request()
        self.answer(review)
        self.app.call('assistant.enroll_quality', {'id': 'r', 'projects': {}}, 'disable')
        with self.assertRaises(Fault):
            self.record(frame, review)
        self.assertFalse(self.app.call('work.list', {'kind': 'task'}))

    def test_enrollment_and_validation_commands_only_take_scoped_paths(self):
        for bad in ('/tmp/run.py', 'tests/../run.py', 'tests/a.py;id', 'tests/-I.py', 'tests/sub//ok.py',
                    'test/run.py', 'tests/.hidden.py', 'tests/foo.sh', 'tests/\nfoo.py'):
            with self.subTest(bad=bad), self.assertRaises(Fault):
                queue.commands_for(PROFILE, bad)
        for profile in [dict(PROFILE, parent='unknown'), dict(PROFILE, base_branch='main..old'),
                        dict(PROFILE, recipe={'commands': [['sh', '-c', '{regression}']]})]:
            with self.assertRaises(Fault):
                self.execute(lambda tx: queue.enroll(tx, self.ctx, 'r', {PROJECT: profile}))
        with self.assertRaises(Fault):
            self.execute(lambda tx: queue.enroll(tx, Context(self.app, 'local', permissions=[]), 'r', {PROJECT: PROFILE}))
        with self.assertRaises(Fault):
            self.execute(lambda tx: queue.enroll(tx, self.ctx, 'r', {'other/repo': PROFILE}))
        frame, review = self.request(test_path='tests/../../run.py')
        self.answer(review)
        with self.assertRaises(Fault):
            self.record(frame, review)
        self.assertFalse(self.execute(lambda tx: tx.rows('assistant_quality_reviews')))
        self.app.call('assistant.enroll_backlog', {'id': 'r', 'projects': []}, 'remove-project')
        self.assertEqual(self.execute(lambda tx: queue.quality_projects(tx, 'r')), {})
