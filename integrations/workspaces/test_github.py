import http.client
import io
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import github_provider as provider
import github_transport as transport


class GitHubTests(unittest.TestCase):
    def setUp(self):
        self.args = dict(project='owner/repo', head='biome/feature', base='main', title='Feature', expected_head_sha='a' * 40)
        self.pr = {'number': 12, 'html_url': 'https://github.com/owner/repo/pull/12',
                   'head': {'repo': {'full_name': 'owner/repo'}, 'ref': 'biome/feature', 'sha': 'a' * 40}, 'base': {'ref': 'main'}}
        self.ref = {'object': {'sha': 'a' * 40}}

    def test_existing_pr_and_concurrent_create(self):
        for sequence, calls in (([self.ref, [self.pr]], 2),
                                ([self.ref, [], provider.GitHubError(422), [self.pr]], 4)):
            with patch.object(provider, 'api', side_effect=sequence) as api:
                result = provider.pull_request(self.args)
                self.assertEqual(result['head_sha'], 'a' * 40)
                self.assertEqual(result['number'], 12)
                self.assertEqual(api.call_count, calls)

    def test_reject_changed_ref_or_pr_head(self):
        for sequence in ([{'object': {'sha': 'b' * 40}}], [self.ref, [], dict(self.pr, head=dict(self.pr['head'], sha='b' * 40))]):
            with patch.object(provider, 'api', side_effect=sequence), self.assertRaises(ValueError):
                provider.pull_request(self.args)

    def test_legacy_task_without_expected_sha_checks_remote_head(self):
        args = dict(self.args)
        args.pop('expected_head_sha')
        moved = dict(self.pr, head=dict(self.pr['head'], sha='b' * 40))
        with patch.object(provider, 'api', side_effect=[self.ref, [moved]]), self.assertRaises(ValueError):
            provider.pull_request(args)

    def test_fork_head_cannot_satisfy_reconciliation(self):
        fork = dict(self.pr, head=dict(self.pr['head'], repo={'full_name': 'fork/repo'}))
        with patch.object(provider, 'api', side_effect=[self.ref, [fork], self.pr]) as api:
            self.assertEqual(provider.pull_request(self.args)['head_sha'], 'a' * 40)
            self.assertEqual(api.call_args.args[0], 'POST')

    def test_credential_stays_out_of_git_and_foreign_path_is_rejected(self):
        with patch.object(transport, 'host_token', return_value='example-dedicated-test-secret'):
            with transport.git_config('owner/repo') as opts:
                from urllib.parse import urlsplit
                self.assertNotIn('example-dedicated-test-secret', repr(opts))
                url = urlsplit(opts[3][4:].split('.insteadOf=')[0])
                actual = opts[3][4:].split('.insteadOf=')[0]
                self.assertEqual(transport.public_output(('To ' + actual).encode(), opts), 'To https://github.com/owner/repo.git')
                for suffix in ('/info/refs?service=foreign', '/../other.git/git-upload-pack', '/../../user'):
                    c = http.client.HTTPConnection(url.hostname, url.port)
                    c.request('GET', url.path + suffix)
                    self.assertEqual(c.getresponse().status, 404)
                    c.close()

    def test_chunked_git_push_stream_and_invalid_project(self):
        raw = io.BytesIO(b'3\r\nabc\r\n2\r\nde\r\n0\r\n\r\n')
        self.assertEqual(b''.join(transport.request_body(raw, {'Transfer-Encoding': 'chunked'})), b'abcde')
        for project in ('owner/..', 'owner/repo/evil', 'owner/repo?token', 'owner/%2e%2e'):
            with self.assertRaises(ValueError):
                transport.source_url(project)

    def test_local_model_discovers_github_through_existing_names(self):
        facade = {'git_status': lambda args: args, 'TOOLS': [{'name': 'git_tools', 'description': 'GitLab'}]}
        provider.bind_agent_tools(facade)
        self.assertIn('GitHub', facade['TOOLS'][0]['description'])
        tool = facade['git_tools']({})['mcp_tools'][0]
        self.assertEqual((tool['name'], tool['contract']), ('create_pull_request', 'git.mcp.call:1'))

    def test_example_schema_is_current(self):
        import hashlib
        path = Path(__file__).resolve().parents[1] / 'proactive_assistant/coding-task-example.json'
        example = json.loads(path.read_text())['git_mcp_request']
        self.assertEqual(example['tool'], provider.TOOLS[0]['name'])
        encoded = json.dumps(provider.PR_SCHEMA, sort_keys=True, separators=(',', ':')).encode()
        self.assertEqual(example['schema_digest'], hashlib.sha256(encoded).hexdigest())
