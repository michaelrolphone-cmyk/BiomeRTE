import importlib.util
import json
import sqlite3
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

transport=types.ModuleType('mac_provider')
transport.save_json=lambda p,d: Path(p).write_text(json.dumps(d))
sys.modules['mac_provider']=transport

def module(name):
    spec=importlib.util.spec_from_file_location(name,Path(__file__).with_name(name+'.py'))
    mod=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod

agent=module('lmstudio_agent')
bridge=module('coding_mcp')

class CodingTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name).resolve()
        self.workspace=self.root/'workspace';self.workspace.mkdir()
        self.cfg={'workspace':str(self.workspace),'integrations':['mcp/files'],'context_length':16384,'terminal_resource':'terminal.test'}
        (self.root/'coding-config.json').write_text(json.dumps(self.cfg))
        self.wait={'id':'delegation-1','question':'Fix and test','context':{},'answer_schema':{'result':'obj'}}
        self.calls=[{'type':'tool_call','tool':'command_status','output':'{"exit_code":0}'}]
        self.response={'model_instance_id':'qwen3.5-9b','response_id':'resp_test','output':self.calls+[{'type':'message','content':'Fixed; tests passed.'}]}

    def test_enrolled_worker_retries_its_recorded_result_after_lost_ack(self):
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.execute('CREATE TABLE work(id TEXT PRIMARY KEY, claimant TEXT NOT NULL, outcome TEXT)')
        event = {'name':agent.TOPIC, 'data':{'realm':'site', 'delegation_id':'one',
                  'run_id':'run', 'workflow':'agent.lmstudio', 'activity':'step'}}
        wait = {'id':'one', 'run':'run', 'workflow':'agent.lmstudio', 'activity':'step',
                'to':'lmstudio', 'state':'open', 'run_state':'running'}
        deliveries = []
        def invoke(name, args, rid=None):
            if name == 'delegation.get':
                return dict(wait)
            if name == 'delegation.claim':
                wait['claimant'] = args['claimant']
                return dict(wait)
            self.assertEqual(name, 'delegation.complete')
            deliveries.append((rid, args))
            if len(deliveries) == 1:
                raise ConnectionError('reply interrupted')
            return {'state':'answered'}
        with patch.object(agent,'infer',return_value={'result':{'text':'model reply'}}) as infer:
            with self.assertRaises(ConnectionError):
                agent.handle(db,event,invoke)
            agent.handle(db,event,invoke)
        self.assertEqual(deliveries[0], deliveries[1])
        infer.assert_called_once()

    def test_workflow_schema_is_used_directly_without_text_double_encoding(self):
        schema={'type':'object','properties':{'facts':{'type':'array'}},'required':['facts']}
        self.wait['context'].update(coding=False,purpose='workflow_reasoning',response_schema=schema)
        response={'model':agent.MODEL,'choices':[{'finish_reason':'stop','message':{'content':'{"facts":[]}'}}]}
        with patch.object(agent,'model_ready'),patch.object(agent,'api',return_value=response) as api:
            result=agent.infer_text(self.wait)
        body=api.call_args.args[1]
        self.assertEqual(body['response_format']['json_schema']['schema'],schema)
        self.assertEqual(body['max_tokens'],-1)
        self.assertEqual(json.loads(result['result']['text']),{'facts':[]})
        self.assertEqual(result['result']['model'],agent.MODEL)

    def test_truncated_workflow_output_remains_a_failure(self):
        self.wait['context'].update(coding=False,purpose='workflow_reasoning',response_schema={})
        response={'model':agent.MODEL,'choices':[{'finish_reason':'length','message':{'content':'{"facts":[]}'}}]}
        with patch.object(agent,'model_ready'),patch.object(agent,'api',return_value=response):
            with self.assertRaisesRegex(ValueError,'finish reason: length'):agent.infer_text(self.wait)

    def screen_wait(self):
        fields = {'path': 'string', 'line': 'integer', 'quote': 'string', 'note': 'string'}
        schema = {'type': 'object', 'properties': {k: {'type': v} for k, v in fields.items()},
                  'required': list(fields), 'additionalProperties': False}
        self.wait['context'].update(coding=False, purpose='workflow_reasoning', direct_inference={'reasoning': 'off', 'max_output_tokens': 320},
                                    model=agent.MODEL, response_schema=schema, excerpts=[{'lines': '1 flag = True'}])
        return {'model_instance_id': agent.MODEL, 'stats': {'input_tokens': 77, 'total_output_tokens': 14,
                'reasoning_output_tokens': 0, 'ignored': 'provider-specific'},
                'output': [{'type': 'message', 'content': '{"path":"","line":0,"quote":"","note":""}'}]}

    def test_direct_quality_screen_uses_admitted_model_with_no_tools_or_stored_history(self):
        from contextlib import nullcontext
        response = self.screen_wait()
        response['model_instance_id'] = 'admitted-instance'
        runtime = Mock()
        runtime.slot.return_value = nullcontext('admitted-instance')
        with patch.object(agent, 'model_ready'), patch.object(agent, 'ModelRuntime', return_value=runtime), \
             patch.object(agent, '_api', return_value=response) as api:
            result = agent.infer_text(self.wait)['result']
        runtime.slot.assert_called_once_with('llm', agent.MODEL)
        path, body = api.call_args.args
        self.assertEqual(path, '/api/v1/chat')
        self.assertEqual(body['model'], 'admitted-instance')
        self.assertEqual(body['reasoning'], 'off')
        self.assertEqual((body['integrations'], body['store'], body['stream']), ([], False, False))
        self.assertEqual(body['max_output_tokens'], 320)
        self.assertNotIn('previous_response_id', body)
        self.assertEqual(result['model'], 'admitted-instance')
        self.assertEqual(json.loads(result['text']), {'path': '', 'line': 0, 'quote': '', 'note': ''})
        self.assertEqual(result['inference']['stats'], {'input_tokens': 77, 'total_output_tokens': 14,
                                                        'reasoning_output_tokens': 0})
        with patch.object(agent, 'model_ready'), patch.object(agent, 'ModelRuntime', return_value=runtime), \
             patch.object(agent, '_api', return_value=dict(response, model='admitted-instance',
                                                           model_instance_id='other')):
            with self.assertRaisesRegex(RuntimeError, 'different model'):
                agent.infer_text(self.wait)

    def test_direct_screen_rejects_unexpected_outputs_and_invalid_json_schema(self):
        valid = self.screen_wait()
        malformed = ['answer {"path":"","line":0,"quote":"","note":""}', '{}',
                     '{"path":"","line":false,"quote":"","note":""}',
                     '{"path":"","line":1,"line":0,"quote":"","note":""}',
                     '{"path":"","line":0,"quote":"","note":"","decision":"queue"}']
        cases = [dict(valid, output=[{'type': 'message', 'content': s}]) for s in malformed]
        cases += [dict(valid, model_instance_id=''), dict(valid, stats={}),
                  dict(valid, stats={'reasoning_output_tokens': 1}), dict(valid, output=[]),
                  dict(valid, output=[*valid['output'], *valid['output']])]
        for kind in ('tool_call', 'invalid_tool_call', 'unknown', 'reasoning'):
            cases.append(dict(valid, output=[{'type': kind, 'content': 'unexpected'}, *valid['output']]))
        with patch.object(agent, 'model_ready'):
            for response in cases:
                with self.subTest(response=response), patch.object(agent, 'api', return_value=response):
                    with self.assertRaises(ValueError):
                        agent.infer_text(self.wait)
            self.wait['context']['response_schema']['properties']['decision'] = {'type': 'array'}
            with patch.object(agent, 'api') as api, self.assertRaises(ValueError):
                agent.infer_text(self.wait)
            api.assert_not_called()

    def test_generic_text_schema_preserves_existing_envelope(self):
        response={'model':agent.MODEL,'choices':[{'finish_reason':'stop','message':{'content':'{"text":"Hello"}'}}]}
        with patch.object(agent,'model_ready'),patch.object(agent,'api',return_value=response) as api:
            result=agent.infer_text(self.wait)
        self.assertEqual(result['result']['text'],'Hello')
        self.assertEqual(api.call_args.args[1]['response_format']['json_schema']['schema']['properties'],{'text':{'type':'string'}})

    def test_other_workflow_can_select_direct_inference_without_a_prediction_limit(self):
        response = self.screen_wait()
        context = self.wait['context']
        context['direct_inference'] = {'reasoning': 'off'}
        context['response_schema'] = {'type': 'object', 'additionalProperties': False, 'required': ['ready'],
            'properties': {'ready': {'type': 'boolean'}, 'value': {'type': 'number'}, 'note': {'type': 'null'}}}
        with patch.object(agent, 'model_ready'), patch.object(agent, 'api', return_value=response) as api:
            for result in ({'ready': True}, {'ready': False, 'value': 4.5, 'note': None}):
                response['output'] = [{'type': 'message', 'content': json.dumps(result)}]
                self.assertEqual(json.loads(agent.infer_text(self.wait)['result']['text']), result)
                self.assertNotIn('max_output_tokens', api.call_args.args[1])
            for invalid in ('{"value":1}', '{"ready":1}', '{"ready":true,"value":false}',
                            '{"ready":true,"value":1e9999}', '{"ready":true,"note":false}'):
                response['output'] = [{'type': 'message', 'content': invalid}]
                with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                    agent.infer_text(self.wait)
        for invalid in ({'reasoning': 'high'}, {'reasoning': 'off', 'integrations': ['tool']},
                        {'reasoning': 'off', 'max_output_tokens': False}, {'reasoning': 'off', 'max_output_tokens': 0}):
            with self.subTest(options=invalid), patch.object(agent, 'api') as api, patch.object(agent, 'model_ready'):
                context['direct_inference'] = invalid
                with self.assertRaises(ValueError):
                    agent.infer_text(self.wait)
                api.assert_not_called()

    def test_native_results_are_checkpointed_with_evidence(self):
        with patch.object(agent,'ROOT',self.root),patch.object(agent,'model_ready'),patch.object(agent,'api',return_value=self.response) as api:
            result=agent.infer(self.wait)
            self.assertEqual(result['result']['tool_calls'],self.calls)
            self.assertEqual(agent.infer(self.wait),result)
            api.assert_called_once()

    def test_interrupted_inference_does_not_replay_tools(self):
        with patch.object(agent,'ROOT',self.root),patch.object(agent,'model_ready'),patch.object(agent,'api',side_effect=ConnectionError) as api:
            with self.assertRaises(ConnectionError):agent.infer(self.wait)
            with self.assertRaisesRegex(RuntimeError,'interrupted'):agent.infer(self.wait)
            api.assert_called_once()

    def test_workspace_escape_rejected_before_inference(self):
        self.wait['context']['workspace']='..'
        with patch.object(agent,'ROOT',self.root),patch.object(agent,'api') as api:
            with self.assertRaises(ValueError):agent.infer(self.wait)
            api.assert_not_called()

    def test_text_only_route_preserved(self):
        self.wait['context']['coding']=False
        with patch.object(agent,'ROOT',self.root),patch.object(agent,'infer_text',return_value={'answer':'ok'}) as plain:
            self.assertEqual(agent.infer(self.wait),{'answer':'ok'})
            plain.assert_called_once_with(self.wait)

    def test_unavailable_task_model_rejected(self):
        with patch.object(agent,'api',return_value={'models':[]}):
            with self.assertRaisesRegex(RuntimeError,'unavailable'):agent.model_ready('missing')

    def test_model_loading_is_deferred_to_shared_admission(self):
        models={'models':[{'key':'chosen','loaded_instances':[]}]}
        with patch.object(agent,'ModelRuntime',Mock()),patch.object(agent,'api',return_value=models) as api:
            self.assertEqual(agent.model_ready('chosen'),'chosen')
            api.assert_called_once_with('/api/v1/models')

    def test_standalone_installation_still_loads_requested_model(self):
        models={'models':[{'key':'chosen','loaded_instances':[]}]}
        with patch.object(agent,'ROOT',self.root),patch.object(agent,'ModelRuntime',None),patch.object(agent,'api',side_effect=[models,{'status':'loaded','instance_id':'chosen'}]) as api:
            agent.model_ready('chosen')
            self.assertEqual(api.call_args.args,('/api/v1/models/load',{'model':'chosen','context_length':16384}))

    def test_context_recovery_remains_inside_shared_admission(self):
        from contextlib import contextmanager
        active=[]
        @contextmanager
        def slot(kind,model):
            active.append((kind,model))
            yield 'actual-instance'
            active.clear()
        runtime=Mock();runtime.slot=slot
        def recover(raw,body,cache,log,**kwargs):
            self.assertEqual(active,[('llm','chosen')])
            self.assertEqual(body['model'],'actual-instance')
            return {'model':'expanded-instance','choices':[]}
        with patch.object(agent,'ModelRuntime',return_value=runtime),patch.object(agent,'complete_text',side_effect=recover) as complete:
            self.assertEqual(agent.api('/v1/chat/completions',{'model':'chosen'})['model'],'expanded-instance')
        self.assertEqual(active,[])
        complete.assert_called_once()

    def test_coding_tools_do_not_enter_text_recovery(self):
        from contextlib import nullcontext
        runtime=Mock();runtime.slot.return_value=nullcontext('chosen')
        with patch.object(agent,'ModelRuntime',return_value=runtime),patch.object(agent,'complete_text') as recover,patch.object(agent,'_api',return_value={'model':'chosen'}) as raw:
            agent.api('/v1/chat/completions',{'model':'chosen','tools':[{'type':'function'}]})
        recover.assert_not_called()
        raw.assert_called_once()

    def test_mcp_token_cannot_be_forwarded_to_another_endpoint(self):
        self.cfg.update(mcp_port=48731,integrations=[{'type':'ephemeral_mcp','server_url':'https://example.com/mcp'}])
        (self.root/'coding-config.json').write_text(json.dumps(self.cfg))
        (self.root/'mcp-token').write_text('private-test-token')
        with patch.object(agent,'ROOT',self.root),patch.object(agent,'model_ready'),patch.object(agent,'api') as api:
            with self.assertRaisesRegex(ValueError,'localhost'):agent.infer(self.wait)
            api.assert_not_called()

    def test_tool_call_round_trip_records_real_mcp_result(self):
        self.cfg.update(inference_api='openai-tools',integrations=[{'allowed_tools':['read_text_file']}])
        (self.root/'coding-config.json').write_text(json.dumps(self.cfg))
        tool_result={'content':[{'type':'text','text':'actual file contents'}]}
        def mcp_call(method,params=None):
            if method=='initialize':return {}
            if method=='tools/list':return {'tools':[{'name':'read_text_file','inputSchema':{'type':'object'}}]}
            self.assertEqual(params,{'name':'read_text_file','arguments':{'path':'fixture.txt'}})
            return tool_result
        responses=[{'choices':[{'finish_reason':'tool_calls','message':{'role':'assistant','content':None,'tool_calls':[{'id':'call_1','type':'function','function':{'name':'read_text_file','arguments':'{"path":"fixture.txt"}'}}]}}]},
                   {'model':agent.MODEL,'choices':[{'finish_reason':'stop','message':{'role':'assistant','content':'Read the file.'}}]}]
        with patch.object(agent,'ROOT',self.root),patch.object(agent,'model_ready'),patch.object(agent,'coding_mcp',side_effect=mcp_call),patch.object(agent,'api',side_effect=responses) as api:
            answer=agent.infer(self.wait)['result']
            self.assertEqual(answer['tool_calls'][0]['output'],tool_result)
            self.assertEqual(api.call_count,2)
            self.assertTrue(answer['response_id'].startswith('local-'))
            messages=api.call_args.args[1]['messages']
            self.assertIn({'role':'tool','tool_call_id':'call_1','content':json.dumps(tool_result)},messages)

    def test_tool_transport_failure_does_not_replay_an_edit(self):
        self.cfg.update(inference_api='openai-tools',integrations=[{'allowed_tools':['edit_file']}])
        (self.root/'coding-config.json').write_text(json.dumps(self.cfg))
        responses=[{}, {'tools':[{'name':'edit_file','inputSchema':{'type':'object'}}]}, ConnectionError('response lost after edit')]
        model={'choices':[{'finish_reason':'tool_calls','message':{'role':'assistant','content':None,'tool_calls':[{'id':'edit_1','function':{'name':'edit_file','arguments':'{}'}}]}}]}
        with patch.object(agent,'ROOT',self.root),patch.object(agent,'model_ready'),patch.object(agent,'coding_mcp',side_effect=responses) as rpc,patch.object(agent,'api',return_value=model):
            with self.assertRaises(ConnectionError):agent.infer(self.wait)
            with self.assertRaisesRegex(RuntimeError,'interrupted'):agent.infer(self.wait)
            self.assertEqual(rpc.call_count,3)

    def test_review_continuation_restores_same_workspace_history(self):
        self.cfg.update(inference_api='openai-tools',integrations=[{'allowed_tools':['read_text_file']}])
        (self.root/'coding-config.json').write_text(json.dumps(self.cfg))
        (self.root/'runs').mkdir()
        previous='a'*64
        history=[{'role':'system','content':'old instructions'},{'role':'user','content':'prior task'},{'role':'assistant','content':'prior answer'}]
        (self.root/'runs'/(previous+'.json')).write_text(json.dumps({'state':'completed','response':{'workspace':str(self.workspace),'messages':history}}))
        self.wait['context']['previous_response_id']='local-'+previous
        rpc=[{}, {'tools':[{'name':'read_text_file','inputSchema':{'type':'object'}}]}]
        response={'choices':[{'finish_reason':'stop','message':{'role':'assistant','content':'Reviewed.'}}]}
        with patch.object(agent,'ROOT',self.root),patch.object(agent,'model_ready'),patch.object(agent,'coding_mcp',side_effect=rpc),patch.object(agent,'api',return_value=response) as api:
            agent.infer(self.wait)
            messages=api.call_args.args[1]['messages']
            self.assertEqual(messages[1:3],history[1:])
            self.assertNotEqual(messages[0]['content'],'old instructions')

    def test_review_cannot_import_another_workspace_history(self):
        self.cfg.update(inference_api='openai-tools',integrations=[{'allowed_tools':['read_text_file']}])
        (self.root/'coding-config.json').write_text(json.dumps(self.cfg))
        (self.root/'runs').mkdir()
        previous='b'*64
        (self.root/'runs'/(previous+'.json')).write_text(json.dumps({'state':'completed','response':{'workspace':'/another-project','messages':[]}}))
        self.wait['context']['previous_response_id']='local-'+previous
        rpc=[{}, {'tools':[{'name':'read_text_file','inputSchema':{'type':'object'}}]}]
        with patch.object(agent,'ROOT',self.root),patch.object(agent,'model_ready'),patch.object(agent,'coding_mcp',side_effect=rpc),patch.object(agent,'api') as api:
            with self.assertRaisesRegex(ValueError,'another workspace'):agent.infer(self.wait)
            api.assert_not_called()

    def test_command_uses_same_identity_after_lost_invoke_reply(self):
        self.root.joinpath('commands').mkdir()
        path=self.root/'commands/lmc-test.json'
        path.write_text(json.dumps({'operation':'lmc-test','stage':'binding','lease':'lease1','script':'true'}))
        calls=[]
        def invoke(op,args=None,rid=None):
            calls.append((op,rid))
            if op=='cap.lease':return {'state':'bound'}
            if op=='cap.invoke' and calls.count((op,rid))==1:raise ConnectionError('reply lost')
            if op=='cap.status':return {'state':'succeeded','result':{'exit_code':0,'evidence':{'quiescent':True}}}
            return {}
        with patch.object(bridge,'ROOT',self.root),patch.object(transport,'invoke',invoke,create=True):
            with self.assertRaises(ConnectionError):bridge.command_status({'operation':'lmc-test'})
            result=bridge.command_status({'operation':'lmc-test'})
            self.assertEqual(result['result']['exit_code'],0)
            bridge.command_status({'operation':'lmc-test'})
            self.assertEqual(calls.count(('cap.invoke','lmc-test-invoke')),2)
            self.assertEqual(calls.count(('cap.release','lmc-test-release')),1)

    def test_uncertain_command_keeps_lease_for_reconciliation(self):
        self.root.joinpath('commands').mkdir()
        (self.root/'commands/lmc-test.json').write_text(json.dumps({'operation':'lmc-test','stage':'submitted','lease':'lease1'}))
        invoke=Mock(return_value={'state':'uncertain'})
        with patch.object(bridge,'ROOT',self.root),patch.object(transport,'invoke',invoke,create=True):
            self.assertEqual(bridge.command_status({'operation':'lmc-test'})['state'],'uncertain')
            invoke.assert_called_once_with('cap.status',{'operation':'lmc-test'})

if __name__=='__main__':unittest.main()
