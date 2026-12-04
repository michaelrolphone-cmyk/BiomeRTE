"""Drive an empty enrolled worker through a timer, pinned reads, review and native task pickup."""
import contextlib
import json
from pathlib import Path
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

import test_delivery as fixture
from biomerte import assistant_backlog, identity
from biomerte.store import uid

sys.path.insert(0, str(fixture.R.parent / 'workspaces'))
import source_inspection


class HourlyQualityWorkflow(unittest.TestCase):
    execute = fixture.Delivery.execute
    install = fixture.Delivery.install
    tearDown = fixture.Delivery.tearDown

    project = 'team/report'
    primary = {'path': 'src/count.py', 'line': 2, 'quote': 'return len(rows) - 1'}
    secondary = {'path': 'tests/test_count.py', 'line': 3, 'quote': 'assert count([42]) == 1'}
    expected_actions = ['scan', 'screen', 'context', 'examine', 'proof', 'verify_estimate']
    model = 'operator-selected-local-model'
    proof_verdict = 'undetermined'

    def call(self, operation, /, **arguments):
        return self.app.call(operation, arguments, uid())

    def setUp(self):
        fixture.Delivery.setUp(self)
        self.install()
        self.history = []
        self.home = Path(self.tmp.name)
        self.repo = self.home / 'upstream'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q', '-b', 'main', self.repo], check=True)
        for path, source in {
            self.primary['path']: 'def count(rows):\n    return len(rows) - 1\n',
            self.secondary['path']: 'from count import count\n\ndef test_one(): assert count([42]) == 1\n',
        }.items():
            file = self.repo / path
            file.parent.mkdir()
            file.write_text(source)
        subprocess.run(['git', '-C', self.repo, 'add', '.'], check=True)
        subprocess.run(['git', '-C', self.repo, '-c', 'user.name=Fixture', '-c',
                        'user.email=test@example.test', 'commit', '-qm', 'Counting fixture'], check=True)
        self.pin = subprocess.check_output(['git', '-C', self.repo, 'rev-parse', 'HEAD'], text=True).strip()
        for mock in (patch.object(source_inspection, 'source_url', return_value=self.repo.as_uri()),
                     patch.object(source_inspection, 'git_config', side_effect=lambda p: contextlib.nullcontext([]))):
            mock.start()
            self.addCleanup(mock.stop)
        clock = patch('time.time', return_value=time.time())
        self.clock = clock.start()
        self.addCleanup(clock.stop)
        self.review_key = str(self.home / 'reviewer')
        public = identity.generate(self.review_key)
        self.reviewer = self.call('peer.trust', public_key=public, label='Fixture ChatGPT reviewer',
                                  scopes=['delegation.target:chatgpt', 'delegation.worker.claim',
                                          'delegation.worker.complete'])['id']
        self.call('assistant.configure', definition=dict(
            fixture.CFG, model=self.model, model_aliases=[self.model], resources=dict(fixture.CFG['resources'], llm='local-model'),
            gitlab_url='https://github.com', context_bytes=16000))
        for name, inputs, resource in [('git.mcp.call', {'arguments': 'obj'}, 'git.mac.test'),
                                       ('agent.lmstudio.delegate', {'request': 'str', 'context': 'obj'}, 'local-model')]:
            contract = self.call('cap.define', name=name, inputs=inputs, outputs={'result': 'obj'})
            self.call('cap.offer', contract=contract['id'], resource=resource, provider='fixture-provider')
        self.call('work.create', id='backlog', kind='workflow', title='Ongoing application quality')
        self.call('assistant.register', definition={
            'id': 'r', 'cycle_definition': 'assistant.lifecycle', 'episode_definition': 'assistant.reasoning',
            'goal': {'description': 'Maintain the application', 'criteria': []},
            'binding_revision': self.execute(lambda tx: tx.need('definitions', 'assistant.lifecycle')['rev']),
            'episode_revision': self.execute(lambda tx: tx.need('definitions', 'assistant.reasoning')['rev']),
        })
        self.call('assistant.enroll_backlog', id='r', projects=[self.project])
        self.call('assistant.enroll_quality', id='r', projects={self.project: {
            'base_branch': 'main', 'parent': 'backlog', 'test_dir': 'tests',
            'recipe': {'commands': [['python3', '{regression}']]}}})
        self.call('assistant.control', id='r', command='resume', command_id='start-worker')

    def provider_result(self, action):
        if action['contract'] == 'git.mcp.call:1':
            request = action['inputs']['arguments']
            self.assertEqual(request['tool'], 'inspect_source')
            args = request['arguments']
            self.history.append(args['mode'])
            page = source_inspection.inspect_source(args, self.home / 'git-cache')
            self.assertEqual(page['commit'], self.pin)
            return {'structuredContent': page, 'isError': False}
        self.assertEqual(action['contract'], 'agent.lmstudio.delegate:1')
        context = action['inputs']['context']
        if 'commit' not in context:
            # The existing responsibility also runs its own initial observation.
            answer = {'facts': [], 'assumptions': [], 'findings': [], 'hypotheses': [],
                      'recommendation': 'no_action', 'proposed_action': None, 'candidate_revision': None}
            return {'model': self.model, 'text': json.dumps(answer)}
        self.assertEqual(context['commit'], self.pin)
        excerpts = {}
        for excerpt in context['excerpts']:
            excerpts.setdefault(excerpt['path'], []).extend(excerpt['lines'].splitlines())
        def row_id(citation):
            return next(int(line.split(']', 1)[0][1:]) for line in excerpts[citation['path']]
                        if citation['quote'] in line)
        self.assertTrue(any(self.primary['quote'] in line for line in excerpts[self.primary['path']]))
        self.assertEqual(context['model'], self.model)
        if 'original_estimate' in context:
            self.history.append('verify_estimate')
            self.assertTrue(context['original_estimate']['analysis'])
            self.assertEqual(context['proof_search']['query'], context['original_estimate']['query'])
            self.assertEqual(context['direct_inference']['max_output_tokens'], 2200)
            answer = {'verdict': self.proof_verdict, 'category': 'correctness', 'first_row': row_id(self.primary),
                      'second_row': row_id(self.secondary), 'expected': 'A singleton has one row.',
                      'observed': 'The code subtracts one from the length.', 'demonstration': 'Trace input [42] through the return expression.',
                      'alternative_check': 'The singleton regression uses a real row, not a header.',
                      'title': 'Count every row', 'acceptance': 'Counting one row returns one.', 'test_path': 'tests/test_count.py'}
            if self.proof_verdict == 'dismissed':
                answer.update(observed='Returning len([42]) gives one.', demonstration='The implementation returns the length unchanged and the singleton test expects one.')
        elif 'note' in context['response_schema']['properties']:
            self.assertEqual(context['direct_inference'], {'reasoning': 'off', 'max_output_tokens': 320})
            self.history.append('screen')
            answer = {'row': row_id(self.primary), 'note': 'Check how many rows callers expect.'}
        else:
            self.assertEqual(context['direct_inference'], {'reasoning': 'off', 'max_output_tokens': 1800})
            self.history.append('examine')
            self.assertTrue(any(self.secondary['quote'] in line for line in excerpts[self.secondary['path']]))
            answer = {'decision': 'confirmed', 'category': 'correctness', 'title': 'Count loses a row',
                      'impact': 'A singleton displays zero.', 'analysis': 'A singleton is expected to have count one.',
                      'counterevidence': 'Neither caller nor contract specifies an excluded header.',
                      'support_row': row_id(self.secondary), 'query': 'count', 'inspect_path': self.secondary['path']}
        return {'model': self.model, 'text': json.dumps(answer)}

    def serve(self):
        self.config_fixture.serve(self.app)
        inbox = self.app.call('provider.poll', {'provider': 'fixture-provider'})
        for fence in inbox['fences']:
            self.call('cap.fenced', provider='fixture-provider', lease=fence['id'], generation=fence['generation'])
        for action in inbox['actions']:
            args = dict(provider='fixture-provider', operation=action['id'], generation=action['generation'])
            self.call('provider.claim', **args)
            self.call('provider.result', **args, state='succeeded', result={'result': self.provider_result(action)})

    def advance_until(self, condition):
        for _ in range(450):
            value = self.execute(condition)
            if value:
                return value
            self.app.tick('site')
            self.serve()
        self.fail(self.execute(lambda tx: [(r['name'], r['state'], [t['at'] for t in r['tokens']],
                                            (r.get('result') or {}).get('error')) for r in tx.rows('runs')]))

    @staticmethod
    def catch(tx):
        return next((t['signal'] for r in tx.matching('runs', states=('running',)) if r['name'] == 'assistant.idle_wait'
                     for t in r['tokens'] if t.get('signal')), None)

    def settled_initial_catch(self, tx):
        # Registration also schedules the existing general observer. Its settlement is a wake
        # event. Let that real activity and wake settle before simulating an idle hour.
        events = [e['seq'] for e in tx.rows('events') if e['topic'] == 'assistant.operation.settled']
        if not events:
            return None
        role = tx.need('assistant_responsibilities', 'r')
        owner = role.get('coverage', {}).get('owner_run')
        if not owner or role.get('active_cycle'):
            return None
        return next((t['signal'] for r in tx.matching('runs', states=('running',))
                     if r['name'] == 'assistant.idle_wait' and r['parent'] == owner
                     for t in r['tokens'] if t.get('signal', {}).get('cursor', -1) >= max(events)), None)

    def run_to_review(self):
        wait = self.advance_until(self.settled_initial_catch)
        self.assertEqual(wait['deadline'], self.clock.return_value + 3600)
        self.clock.return_value = wait['deadline'] - 1
        self.app.tick('site')
        self.assertEqual(self.history, [])
        self.assertFalse(self.execute(lambda tx: any(r['name'] == 'assistant.quality_scan' for r in tx.rows('runs'))))
        self.clock.return_value += 1
        review = self.advance_until(lambda tx: next((w for w in tx.rows('waits')
                                  if w.get('activity') == 'verify_finding' and w['state'] == 'open'), None))
        self.assertEqual(self.history, self.expected_actions)
        self.assertEqual(review['to'], 'chatgpt')
        finding = review['context']
        self.assertEqual(finding['commit'], self.pin)
        self.assertEqual({c['path'] for c in finding['citations']}, {self.primary['path'], self.secondary['path']})
        self.assertEqual(len(set(finding['operations'].values())), 6)
        self.assertEqual(finding['local_proof']['verdict'], 'undetermined')
        self.assertFalse(self.execute(lambda tx: tx.rows('assistant_quality_queue')))
        return review

    def reviewer_call(self, name, arguments):
        request = uid()
        envelope = {'site': self.app.site, 'realm': 'site', 'operation': name, 'arguments': arguments, 'id': request}
        auth = {'actor': self.reviewer, 'signature': identity.sign(self.review_key, envelope)}
        return self.app.call(name, arguments, request, auth=auth)

    def decide(self, review, verdict, *, test_path=None, title='Count every row', criteria=None, evidence=None):
        claim = {'id': review['id'], 'claimant': 'fixture-chatgpt'}
        self.reviewer_call('delegation.worker.claim', claim)
        evidence = evidence or ('The singleton test expects one, while the implementation returns zero.' if verdict == 'queue'
                                else 'These files alone do not establish the intended public contract for row totals.')
        result = {'decision': verdict, 'candidate_id': review['context']['id'], 'revision': self.pin,
                  'evidence': evidence, 'category': review['context']['category'],
                  'title': title, 'criteria': criteria or ['Counting one row returns one.'],
                  'delegation_id': review['id'], 'test_path': test_path or self.secondary['path']}
        self.reviewer_call('delegation.worker.complete', dict(claim, result=result))
        return self.advance_until(lambda tx: tx.get('assistant_quality_reviews', review['id']))

    def test_verified_finding_is_picked_up_through_the_ordinary_backlog(self):
        review = self.run_to_review()
        # The pending reviewer handoff and its evidence must survive a controller restart.
        self.app = fixture.Application(self.tmp.name)
        self.tx = self.app.stores['site']
        stored = self.decide(review, 'queue')
        self.assertEqual(stored['claim_actor'], self.reviewer)
        receipt = stored['receipt']
        task_id = receipt['task_id']
        item = self.advance_until(lambda tx: next((w for w in tx.rows('work')
                                      if w['id'] == task_id and w['state'] == 'running' and w['attempts']), None))
        self.assertEqual((item['assigned'], item['parent']), ('r', 'backlog'))
        self.assertEqual(item['criteria'], ['Counting one row returns one.'])
        signed = self.execute(lambda tx: assistant_backlog.input_revision(tx, tx.need('assistant_backlog_policies','r'), item))
        self.assertEqual(signed['rev'], receipt['input_revision'])
        identity.verify(self.app.config['public_key'], signed['signature'], {'revision': signed['rev'], 'writer': signed['writer']})
        self.assertEqual(signed['body']['source_request']['base_commit'], self.pin)
        self.assertEqual(signed['body']['build_test_recipe'], {'commands': [['python3', self.secondary['path']]]})
        evidence, = signed['links']
        key, rev = evidence.split('@')
        self.assertIn(evidence, item['context'])
        document = self.call('knowledge.get', key=key, rev=rev)
        self.assertEqual(document['body']['decision']['delegation_id'], review['id'])
        self.assertEqual(document['body']['finding']['id'], receipt['finding_id'])
        run = self.call('process.get', run=item['attempts'][0])
        self.assertEqual(run['name'], 'assistant.reasoning')
        self.assertEqual(run['task'], task_id)

    def test_bad_row_and_malformed_context_recover_once_against_the_same_sources(self):
        original = self.provider_result
        failed = set()
        def answer(action):
            result = original(action)
            stage = self.history[-1] if self.history else ''
            if action['contract'] == 'agent.lmstudio.delegate:1' and stage in ('screen', 'examine') and stage not in failed:
                failed.add(stage)
                result['text'] = '{"row":9999,"note":"bad coordinate"}' if stage == 'screen' else '{'
            return result
        self.expected_actions = ['scan', 'screen', 'screen', 'context', 'examine', 'examine', 'proof', 'verify_estimate']
        with patch.object(self, 'provider_result', side_effect=answer):
            review = self.run_to_review()
        self.assertEqual(review['context']['commit'], self.pin)
        self.assertEqual(self.decide(review, 'dismiss')['receipt']['state'], 'dismiss')

    def use_missing_script_checkout(self):
        doc = 'docs/host.md'
        path = self.repo / doc
        path.parent.mkdir()
        path.write_text('Run from this checkout:\n\n```sh\npython scripts/verify_layout.py\n```\n')
        subprocess.run(['git', '-C', self.repo, 'add', doc], check=True)
        subprocess.run(['git', '-C', self.repo, '-c', 'user.name=Fixture', '-c', 'user.email=test@example.test',
                        'commit', '-qm', 'Describe host qualification'], check=True)
        self.pin = subprocess.check_output(['git', '-C', self.repo, 'rev-parse', 'HEAD'], text=True).strip()
        self.primary = {'path': doc, 'line': 4, 'quote': 'python scripts/verify_layout.py'}
        self.secondary = {'path': doc, 'line': 1, 'quote': 'Run from this checkout:'}
        return doc

    def test_two_pinned_checks_and_explicit_checkout_instruction_reach_independent_review(self):
        doc = self.use_missing_script_checkout()
        original = self.provider_result
        def disagree(action):
            if 'checkout_check' not in action['inputs'].get('context', {}) or 'original_estimate' in action['inputs'].get('context', {}):
                return original(action)
            context = action['inputs']['context']
            self.assertEqual(context['checkout_check']['script'], 'scripts/verify_layout.py')
            if 'note' in context['response_schema']['properties']:
                return original(action)
            self.history.append('examine')
            answer = {'decision': 'dismissed', 'category': 'none', 'title': '', 'impact': '',
                      'analysis': 'Perhaps the test has not been written yet.', 'counterevidence': 'The guide mentions qualification.',
                      'support_row': 0, 'query': 'verify_layout.py', 'inspect_path': ''}
            return {'model': self.model, 'text': json.dumps(answer)}
        with patch.object(self, 'provider_result', side_effect=disagree):
            review = self.run_to_review()
        finding = review['context']
        self.assertEqual(finding['local_decision'], 'dismissed')
        self.assertIn('not been written', finding['analysis'])
        self.assertEqual([(c['path'], c['line']) for c in finding['citations']], [(doc, 4), (doc, 1)])
        stored = self.decide(review, 'queue', test_path='tests/test_documented_commands.py',
                             title='Supply a runnable layout verification command',
                             criteria=['The documented checker is available from the pinned checkout.'],
                             evidence='The explicit checkout instructions reference a script absent from the tree.')
        self.assertTrue(stored['receipt']['task_id'])

    def test_model_can_disprove_its_dismissal_and_queue_the_documented_missing_script(self):
        self.use_missing_script_checkout()
        self.proof_verdict = 'confirmed'
        original = self.provider_result
        def answer(action):
            reply = original(action)
            ctx = action['inputs'].get('context', {})
            result = json.loads(reply['text']) if 'text' in reply else {}
            if 'query' in result:
                result.update(decision='dismissed', analysis='The check might be created during qualification.',
                              counterevidence='The guide explicitly directs the reader to run the script.',
                              query='verify_layout.py', inspect_path='scripts/verify_layout.py')
            if 'original_estimate' in ctx:
                self.assertEqual(ctx['original_estimate']['decision'], 'dismissed')
                self.assertEqual(ctx['answer_shape']['second_row'],ctx['checkout_instruction_row'])
                self.assertFalse(ctx['proof_search']['path_tracked'])
                self.assertEqual(ctx['proof_search']['documented_script']['example_paths'], ['docs/host.md'])
                result.update(category='documentation', title='Supply a runnable layout verification command',
                              acceptance='The documented host command runs from a clean checkout.',
                              expected='The qualification script is available from the checkout.',
                              observed='The exact script is absent from the pinned tree.',
                              demonstration='Compare the command and working-directory instruction with the tracked paths.',
                              alternative_check='The only filename reference in eligible sources is the guide.',
                              test_path='tests')
            return dict(reply, text=json.dumps(result)) if 'text' in reply else reply
        with patch.object(self, 'provider_result', side_effect=answer):
            scan = self.finish_local_scan()
        self.assertEqual(scan['result']['state'], 'queued')
        finding, = self.execute(lambda tx: tx.rows('assistant_quality_findings'))
        self.assertEqual((finding['original_estimate']['decision'], finding['local_proof']['verdict']),
                         ('dismissed', 'confirmed'))

    def finish_local_scan(self):
        self.clock.return_value = self.advance_until(self.settled_initial_catch)['deadline']
        scan = self.advance_until(lambda tx: next((r for r in tx.rows('runs')
                                  if r['name'] == 'assistant.quality_scan' and r['state'] == 'completed'), None))
        self.assertFalse(self.execute(lambda tx: any(w.get('activity') == 'verify_finding' for w in tx.rows('waits'))))
        return scan

    def test_proven_finding_enters_the_enrolled_backlog_without_a_paid_review(self):
        self.proof_verdict = 'confirmed'
        scan = self.finish_local_scan()
        self.assertEqual(scan['result']['state'], 'queued')
        item = self.advance_until(lambda tx: next((w for w in tx.rows('work')
                                  if w['id'] == scan['result']['task_id'] and w['attempts']), None))
        self.assertEqual((item['assigned'], item['parent']), ('r', 'backlog'))
        self.assertEqual(self.history, self.expected_actions)
        stored, = self.execute(lambda tx: tx.rows('assistant_quality_reviews'))
        self.assertEqual(stored['model'], self.model)
        self.assertIn('proof_operation', stored['receipt'])
        self.assertNotIn('delegation_id', stored['receipt'])
        finding, = self.execute(lambda tx: tx.rows('assistant_quality_findings'))
        self.assertEqual(stored['proof_operation'], finding['operations']['proof_args'])
        self.assertEqual(finding['proof_citations'][0]['blob'], finding['blob'])
        self.assertEqual(self.execute(lambda tx: len(tx.rows('assistant_quality_queue'))), 1)

    def test_model_can_reverse_its_initial_confirmation_and_close_locally(self):
        (self.repo / 'src/count.py').write_text('def count(rows):\n    return len(rows)\n')
        subprocess.run(['git', '-C', self.repo, 'add', 'src/count.py'], check=True)
        subprocess.run(['git', '-C', self.repo, '-c', 'user.name=Fixture', '-c', 'user.email=test@example.test',
                        'commit', '-qm', 'Count includes every row'], check=True)
        self.pin = subprocess.check_output(['git', '-C', self.repo, 'rev-parse', 'HEAD'], text=True).strip()
        self.primary = dict(self.primary, quote='return len(rows)')
        self.proof_verdict = 'dismissed'
        scan = self.finish_local_scan()
        self.assertEqual(scan['result'], {'state': 'dismissed', 'task_id': ''})
        finding, = self.execute(lambda tx: tx.rows('assistant_quality_findings'))
        self.assertEqual(finding['original_estimate']['decision'], 'confirmed')
        self.assertEqual(finding['local_proof']['verdict'], 'dismissed')
        self.assertEqual(len(self.execute(lambda tx: tx.rows('assistant_quality_decisions'))), 1)

    def test_selected_model_finishes_its_own_estimate_across_a_configuration_change(self):
        self.proof_verdict = 'confirmed'
        original = self.provider_result
        reconfigured = []
        def switch_after_estimate(action):
            answer = original(action)
            context = action['inputs'].get('context', {})
            if 'query' in context.get('response_schema', {}).get('properties', {}) and not reconfigured:
                new_model = 'next-operator-selection'
                self.call('assistant.configure', definition=dict(
                    fixture.CFG, model=new_model, model_aliases=[new_model],
                    resources=dict(fixture.CFG['resources'], llm='next-provider'),
                    gitlab_url='https://github.com', context_bytes=16000))
                reconfigured.append(new_model)
            return answer
        with patch.object(self, 'provider_result', side_effect=switch_after_estimate):
            result = self.finish_local_scan()
        self.assertEqual(len(reconfigured), 1)
        self.assertEqual(result['result']['state'], 'queued')
        record, = self.execute(lambda tx: tx.rows('assistant_quality_reviews'))
        self.assertEqual(record['model'], self.model)

    def test_another_model_or_an_invalid_citation_cannot_authorize_local_work(self):
        self.proof_verdict = 'confirmed'
        self.clock.return_value = self.advance_until(self.settled_initial_catch)['deadline']
        original = self.provider_result
        calls = []
        def unusable(action):
            reply = original(action)
            if 'original_estimate' in action['inputs'].get('context', {}):
                calls.append(action['id'])
                if len(calls) == 1:
                    reply['model'] = 'different-local-model'
                else:
                    answer = json.loads(reply['text'])
                    answer['second_row'] = answer['first_row']
                    reply['text'] = json.dumps(answer)
            return reply
        with patch.object(self, 'provider_result', side_effect=unusable):
            review = self.advance_until(lambda tx: next((w for w in tx.rows('waits')
                                       if w.get('activity') == 'verify_finding'), None))
        self.assertEqual(len(calls), 2)
        self.assertIn('same source location', review['context']['unresolved_reason'])
        self.assertEqual(review['context']['original_estimate']['decision'], 'confirmed')
        self.assertFalse(self.execute(lambda tx: tx.rows('assistant_quality_queue')))

    def test_persistent_bad_screen_stops_after_one_retry_and_leaves_wait_armed(self):
        original = self.provider_result
        def answer(action):
            result = original(action)
            if 'note' in action['inputs'].get('context', {}).get('response_schema', {}).get('properties', {}):
                result['text'] = '{'
            return result
        wait = self.advance_until(self.settled_initial_catch)
        self.clock.return_value = wait['deadline']
        with patch.object(self, 'provider_result', side_effect=answer):
            scan = self.advance_until(lambda tx: next((r for r in tx.rows('runs')
                                      if r['name'] == 'assistant.quality_scan' and r['state'] == 'completed'), None))
        self.assertEqual(self.history, ['scan', 'screen', 'screen'])
        self.assertEqual(scan['result']['state'], 'failed')
        self.assertFalse(self.execute(lambda tx: tx.rows('assistant_quality_queue')))
        self.assertGreater(self.advance_until(self.catch)['deadline'], self.clock.return_value)

    def test_ordinary_work_is_picked_up_while_chatgpt_review_is_open(self):
        review = self.run_to_review()
        task = 'scheduled-fix'
        body = json.loads((fixture.R / 'coding-task-example.json').read_text())
        body.pop('note')
        body.update(goal={'description': 'Carry out the scheduled fix.'})
        body['source_request'].update(project=self.project, url='https://github.com/' + self.project + '.git',
                                      base_commit=self.pin, branch='biome/' + task)
        body['git_mcp_request']['arguments'].update(project=self.project, head='biome/' + task)
        key = 'assistant.task.' + task
        revision = self.call('knowledge.put', key=key, body=body)['rev']
        item = self.call('work.create', kind='task', id=task, title='Scheduled fix', parent='backlog',
                         criteria=['The existing test passes.'], context=[key + '@' + revision])
        self.call('work.update', id=task, revision=item['revision'], changes={'assigned': 'r'})
        item = self.advance_until(lambda tx: next((w for w in tx.rows('work')
                                      if w['id'] == task and w['state'] == 'running' and w['attempts']), None))
        self.assertEqual(self.call('process.get', run=item['attempts'][0])['name'], 'assistant.reasoning')
        self.assertEqual(self.call('delegation.get', id=review['id'])['state'], 'open')
        self.assertFalse(self.execute(lambda tx: tx.rows('assistant_quality_queue')))

    def test_rejected_finding_rearms_the_hourly_wait_without_queueing(self):
        review = self.run_to_review()
        stored = self.decide(review, 'dismiss')
        self.assertEqual(stored['receipt']['state'], 'dismiss')
        self.assertEqual(self.advance_until(self.catch)['deadline'], self.clock.return_value + 3600)
        self.assertFalse(self.execute(lambda tx: tx.rows('assistant_quality_queue')))
        self.assertFalse(self.execute(lambda tx: any(w['kind'] == 'task' for w in tx.rows('work'))))


if __name__ == '__main__':
    unittest.main()
