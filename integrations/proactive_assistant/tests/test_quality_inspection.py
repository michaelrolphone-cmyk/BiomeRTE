"""The local source-quality process may promote only observations present in pinned context."""
import copy
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from biomerte import assistant_quality as quality, continuation
from biomerte.store import Fault, digest


class Records:
    def __init__(self):
        self.tables = {}

    def put(self, table, key, value):
        self.tables.setdefault(table, {})[key] = copy.deepcopy(value)

    def need(self, table, key):
        return self.tables[table][key]

    def get(self, table, key, default=None):
        return self.tables.get(table, {}).get(key, default)


class Inspection(unittest.TestCase):
    sha = 'a' * 40
    blob = 'b' * 40
    source_path = 'src/count.py'
    test_path = 'tests/test_count.py'
    anchor = 'return len(rows) - 1'
    supporting = 'assert count([row]) == 1'
    next_cursor = {'path': 'src/display.py', 'line': 28}
    profile = {'base_branch': 'main', 'recipe': {'commands': [['python3', '{regression}']]},
               'parent': 'work-unified', 'test_dir': 'tests'}

    def setUp(self):
        self.tx = Records()
        self.ctx = SimpleNamespace(workflow={'name': 'assistant.quality_scan', 'run_id': 'scan-1',
                                             'node': 'prepare', 'token_id': 'scan-token'})
        for replacement in (
            patch.object(quality, 'owned', side_effect=lambda tx, ctx, f: quality.assistant.wf_context(ctx, f)),
            patch.object(quality, 'profiles', return_value={'org/app': self.profile, 'org/service': self.profile}),
            patch.object(quality, 'prior_review', return_value=None),
        ):
            replacement.start()
            self.addCleanup(replacement.stop)
        self.role = {'responsibility_id': 'developer', 'cycle_id': 'cycle', 'owner_epoch': 3}
        self.tx.put('assistant_quality_policies', 'developer', {'revision': 2, 'backlog_revision': 4})
        self.tx.put('assistant_config', 'current', {
            'operator_approved': True, 'resources': {'git': 'git.mac', 'llm': 'llm.local'},
            'context_bytes': 16000, 'model': 'qwen-3b', 'model_aliases': ['qwen-3b'],
        })
        self.frame = quality.prepare(self.tx, self.ctx, self.role)

    def operation(self, key, raw):
        git = key in ('scan_args', 'context_args')
        resource = self.frame['git_resource' if git else 'llm_resource']
        contract = 'git.mcp.call:1' if git else 'agent.lmstudio.delegate:1'
        operation = self.ctx.workflow['run_id'] + '-' + key
        lease = operation + '-lease'
        action = {'id': operation, 'state': 'succeeded', 'contract': contract, 'resource': resource,
                  'provider': resource, 'inputs': self.frame[key], 'lease': lease, 'result': raw}
        self.tx.put('leases', lease, {'resource': resource, 'task': digest([
            self.ctx.workflow['run_id'], self.ctx.workflow['token_id'], key])})
        self.tx.put('actions', operation, action)
        return continuation.outcome({'id': self.ctx.workflow['run_id']}, {'at': key}, 'biome',
                                    contract, resource, action)

    def source(self, key, excerpts, **changes):
        body = {'project': self.frame['project'], 'base_branch': 'main', 'commit': self.sha,
                'excerpts': excerpts, 'nearby_paths': [self.test_path], 'next_cursor': self.next_cursor,
                **changes}
        return self.operation(key, {'ok': True, 'result': {'isError': False, 'structuredContent': body}})

    def model(self, key, data, model='qwen-3b'):
        return self.operation(key, {'ok': True, 'result': {'model': model, 'text': json.dumps(data)}})

    def excerpt(self, path, start, lines, **fields):
        return {'path': path, 'blob': self.blob if path == self.source_path else 'c' * 40,
                'start_line': start, 'end_line': start + len(lines) - 1, 'text': '\n'.join(lines), **fields}

    def screen(self, excerpts=None):
        if excerpts is None:
            excerpts = [self.excerpt(self.source_path, 10, ['def count(rows):', '    ' + self.anchor])]
        self.frame = quality.screen(self.tx, self.ctx, self.frame, self.source('scan_args', excerpts))

    def first_answer(self):
        return {'category': 'correctness', 'title': 'Count drops the first row',
                'observation': 'A singleton returns zero.', 'impact': 'Displayed row counts are low.',
                'location': {'path': self.source_path, 'line': 11, 'quote': self.anchor},
                'symbol': 'count', 'related_paths': [self.test_path]}

    def candidate(self):
        self.screen()
        self.frame = quality.candidate(self.tx, self.ctx, self.frame,
                                       self.model('screen_args', self.first_answer()))

    def examine(self):
        self.candidate()
        excerpts = [self.excerpt(self.source_path, 8, ['# Count visible rows', '', 'def count(rows):',
                                                       '    ' + self.anchor]),
                    self.excerpt(self.test_path, 20, ['def test_single_row():', '    ' + self.supporting])]
        self.frame = quality.examine(self.tx, self.ctx, self.frame, self.source('context_args', excerpts))

    def last_answer(self):
        return {'decision': 'confirmed', 'analysis': 'A counted singleton returns zero but the contract expects one.',
                'counterevidence': 'The caller passes rows only, with no leading header to skip.',
                'citations': [self.first_answer()['location'],
                              {'path': self.test_path, 'line': 21, 'quote': self.supporting}]}

    def test_all_evidence_and_native_receipts_reach_independent_reviewer(self):
        self.examine()
        outcome = quality.conclude(self.tx, self.ctx, self.frame, self.model('examine_args', self.last_answer()))
        self.assertTrue(outcome['confirmed'])
        record = self.tx.need('assistant_quality_findings', outcome['finding_id'])
        self.assertEqual(record, outcome['review_context'])
        self.assertEqual(record['commit'], self.sha)
        self.assertEqual(record['anchor'], self.anchor)
        self.assertEqual(record['anchor_context'], ['def count(rows):', self.anchor])
        self.assertEqual({c['path'] for c in record['citations']}, {self.test_path, self.source_path})
        self.assertEqual(set(record['operations']), {'scan_args', 'context_args', 'screen_args', 'examine_args'})
        self.assertEqual(record['policy_revision'], 2)
        self.assertEqual(record['backlog_revision'], 4)
        self.assertEqual(record['validation'], {'test_dir': 'tests', 'requires_test_path': True})
        self.assertTrue(record['evidence'][1]['text'].endswith(self.supporting))
        self.assertNotIn('work', self.tx.tables)

    def test_native_page_rotates_even_when_model_is_wrong(self):
        self.screen()
        with self.assertRaisesRegex(Fault, 'Unexpected actual model'):
            quality.candidate(self.tx, self.ctx, self.frame, self.model('screen_args', self.first_answer(), 'other'))
        self.ctx.workflow['run_id'] = 'scan-2'
        self.assertEqual(quality.prepare(self.tx, self.ctx, self.role)['project'], 'org/service')
        self.ctx.workflow['run_id'] = 'scan-3'
        next_frame = quality.prepare(self.tx, self.ctx, self.role)
        self.assertEqual(next_frame['project'], 'org/app')
        self.assertEqual(next_frame['scan_args']['arguments']['arguments']['cursor'], self.next_cursor)

    def test_blank_source_and_no_issue_have_no_candidate(self):
        self.screen([])
        self.assertFalse(self.frame['has_source'])
        self.screen()
        answer = self.first_answer()
        answer.update(category='none', title='', observation='', impact='',
                      location={'path': '', 'line': 0, 'quote': ''}, symbol='', related_paths=[])
        self.assertFalse(quality.candidate(self.tx, self.ctx, self.frame,
                                           self.model('screen_args', answer))['candidate_found'])

    def test_untrusted_inline_summary_cannot_replace_provider_data(self):
        self.screen()
        packet = self.model('screen_args', self.first_answer())
        packet.update(result_inline=False, result=None)
        self.assertTrue(quality.candidate(self.tx, self.ctx, self.frame, packet)['candidate_found'])
        self.tx.need('actions', packet['operation_id'])['inputs']['request'] = 'changed'
        with self.assertRaisesRegex(Fault, 'pinned request'):
            quality.candidate(self.tx, self.ctx, self.frame, packet)

    def test_cross_run_replay_rejected_even_with_same_inputs(self):
        self.screen()
        packet = self.model('screen_args', self.first_answer())
        self.ctx.workflow['run_id'] = 'other'
        packet['run_id'] = 'other'
        with self.assertRaisesRegex(Fault, 'pinned request'):
            quality.candidate(self.tx, self.ctx, self.frame, packet)

    def test_different_revision_or_blob_cannot_be_used_as_context(self):
        self.candidate()
        for commit, blob in [('d' * 40, self.blob), (self.sha, 'e' * 40)]:
            with self.subTest(commit=commit, blob=blob), self.assertRaises(Fault):
                excerpts = [self.excerpt(self.source_path, 11, [self.anchor], blob=blob)]
                quality.examine(self.tx, self.ctx, self.frame, self.source('context_args', excerpts, commit=commit))

    def test_dismissed_and_insufficient_observations_never_offer_review(self):
        self.examine()
        for decision in ('dismissed', 'insufficient_context'):
            result = dict(self.last_answer(), decision=decision, citations=[])
            frame = quality.conclude(self.tx, self.ctx, self.frame, self.model('examine_args', result))
            self.assertFalse(frame['confirmed'])
            self.assertEqual(frame['local_decision'], decision)
            self.assertNotIn('review_context', frame)
        self.assertNotIn('assistant_quality_findings', self.tx.tables)

    def test_confirmation_requires_distinct_actual_surrounding_source(self):
        self.examine()
        for quote, path in [(self.anchor, self.source_path), ('absent source text', self.test_path)]:
            result = self.last_answer()
            result['citations'][1].update(path=path, quote=quote)
            with self.subTest(quote=quote), self.assertRaises(Fault):
                quality.conclude(self.tx, self.ctx, self.frame, self.model('examine_args', result))
        self.assertNotIn('assistant_quality_findings', self.tx.tables)

    def test_clipped_source_lines_cannot_supply_an_anchor(self):
        self.screen([self.excerpt(self.source_path, 11, [self.anchor], partial_lines=[11])])
        with self.assertRaisesRegex(Fault, 'absent or ambiguous'):
            quality.candidate(self.tx, self.ctx, self.frame, self.model('screen_args', self.first_answer()))

    def test_row_selection_reconstructs_original_lines_and_excludes_clipped_or_blank_rows(self):
        self.frame = quality.prepare(self.tx, self.ctx, self.role, evidence_scan=True)
        primary = self.excerpt(self.source_path, 8, ['truncated', '', '    ' + self.anchor], partial_lines=[8])
        self.frame = quality.screen(self.tx, self.ctx, self.frame, self.source('scan_args', [primary]), triage=True)
        rendered = self.frame['screen_args']['context']['excerpts'][0]['lines']
        self.assertIn('[1]     ' + self.anchor, rendered)
        with self.assertRaisesRegex(Fault, 'outside'):
            quality.candidate(self.tx, self.ctx, self.frame, self.model('screen_args', {'row': 2, 'note': 'invalid'}))
        self.frame = quality.candidate(self.tx, self.ctx, self.frame,
                                       self.model('screen_args', {'row': 1, 'note': 'Check singleton result.'}))
        self.assertEqual(self.frame['candidate']['line'], 10)
        other = self.excerpt(self.test_path, 21, [self.supporting])
        self.frame = quality.examine(self.tx, self.ctx, self.frame, self.source('context_args', [primary, other]))
        answer = dict(self.last_answer(), category='correctness', title='Off by one', impact='Wrong count', support_row=2)
        del answer['citations']
        with self.assertRaisesRegex(Fault, 'independent'):
            quality.conclude(self.tx, self.ctx, self.frame, self.model('examine_args', dict(answer, support_row=1)))
        verdict = quality.conclude(self.tx, self.ctx, self.frame, self.model('examine_args', answer))
        self.assertEqual([(c['line'], c['quote']) for c in verdict['review_context']['citations']],
                         [(10, self.anchor), (21, self.supporting)])

    def test_prior_review_suppresses_repeated_delegation(self):
        self.examine()
        with patch.object(quality, 'prior_review', return_value={'action': 'queue'}):
            outcome = quality.conclude(self.tx, self.ctx, self.frame, self.model('examine_args', self.last_answer()))
        self.assertFalse(outcome['confirmed'])

    def test_triage_can_choose_no_location_without_claiming_a_defect(self):
        source = self.source('scan_args', [self.excerpt(self.source_path, 11, [self.anchor])])
        self.frame = quality.screen(self.tx, self.ctx, self.frame, source, triage=True)
        self.assertEqual(set(self.frame['screen_args']['context']['response_schema']['properties']),
                         {'path', 'line', 'quote', 'note'})
        empty = {'path': '', 'line': 0, 'quote': '', 'note': ''}
        result = quality.candidate(self.tx, self.ctx, self.frame, self.model('screen_args', empty))
        self.assertFalse(result['candidate_found'])
        with self.assertRaises(Fault):
            quality.candidate(self.tx, self.ctx, self.frame, self.model('screen_args', dict(empty, note='Check this.')))
        self.assertNotIn('assistant_quality_findings', self.tx.tables)

    def test_triage_requires_actual_context_before_assigning_category_and_impact(self):
        primary = self.excerpt(self.source_path, 11, [self.anchor])
        self.frame = quality.screen(self.tx, self.ctx, self.frame, self.source('scan_args', [primary]), triage=True,
                                    direct_inference={'reasoning': 'off', 'max_output_tokens': 320})
        self.assertEqual(self.frame['screen_args']['context']['direct_inference'], {'reasoning': 'off', 'max_output_tokens': 320})
        note = dict(self.first_answer()['location'], note='Check how many rows a caller expects.')
        self.frame = quality.candidate(self.tx, self.ctx, self.frame, self.model('screen_args', note))
        self.assertNotIn('category', self.frame['candidate'])
        self.assertNotIn('impact', self.frame['candidate'])
        excerpts = [primary, self.excerpt(self.test_path, 21, [self.supporting])]
        self.frame = quality.examine(self.tx, self.ctx, self.frame, self.source('context_args', excerpts))
        self.assertNotIn('direct_inference', self.frame['examine_args']['context'])
        answer = dict(self.last_answer(), category='correctness', title='Count loses one row',
                      impact='A singleton produces zero.')
        with self.assertRaisesRegex(Fault, 'category'):
            quality.conclude(self.tx, self.ctx, self.frame, self.model('examine_args', dict(answer, category='none')))
        frame = quality.conclude(self.tx, self.ctx, self.frame, self.model('examine_args', answer))
        record = self.tx.need('assistant_quality_findings', frame['finding_id'])
        self.assertEqual(record['impact'], answer['impact'])
        self.assertEqual(record['category'], answer['category'])
        self.assertEqual(record['anchor'], self.anchor)

    def test_changed_policy_cannot_promote_finding(self):
        self.examine()
        self.tx.need('assistant_quality_policies', 'developer')['revision'] += 1
        with self.assertRaisesRegex(Fault, 'policy changed'):
            quality.conclude(self.tx, self.ctx, self.frame, self.model('examine_args', self.last_answer()))

    def test_checkout_disagreement_requires_an_explicit_working_directory_in_the_same_block(self):
        path, script = 'docs/guide.md', 'python scripts/missing.py'
        for heading, prefix, expected in [('Historical examples:', [], False),
                                           ('Run from this checkout:', ['cd /another/checkout'], False),
                                           ('Run from this checkout:', ['python tools/setup.py && cd generated'], False),
                                           ('Run from this checkout:', [], True)]:
            lines = [heading, '', '```sh', *prefix, script]
            source = self.excerpt(path, 10, lines, partial_lines=[])
            issue = {'path': path, 'line': 9+len(lines)}
            self.assertEqual(bool(quality.checkout_instruction([source], issue)), expected)
