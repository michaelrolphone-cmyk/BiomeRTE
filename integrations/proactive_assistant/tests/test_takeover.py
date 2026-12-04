import copy
import base64
import hashlib
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import test_delivery as fixture
from biomerte import assistant_support as assistant, assistant_workspace_runner as runner
from biomerte import assistant_workspaces as workspaces
from biomerte import process, assistant_coding as coding
from biomerte.xmlprofile import compile_xml
from biomerte.assistant_routing import select, selectable_work
from biomerte.store import Fault


class Takeover(unittest.TestCase):
    setUp = fixture.Delivery.setUp
    tearDown = fixture.Delivery.tearDown
    execute = fixture.Delivery.execute
    frame = fixture.Delivery.frame

    def test_default_policy_checks_in_every_five_turns_and_preserves_fifteen_attempts(self):
        self.run_development(passing_attempts=range(1, 16), expected_reviews=[5, 10, 15])

    def test_early_rejections_consume_their_rounds_and_preserve_remaining_attempts(self):
        self.run_development(passing_attempts=range(1, 16), expected_reviews=[1, 6, 15],
                             early_candidate_review=True)

    def test_configured_two_by_two_policy_survives_restart_and_changed_setting(self):
        self.run_development(passing_attempts=(1, 3), expected_reviews=[1, 4], early_candidate_review=True,
                             local_attempts_per_review=2, review_rounds=2, retry_seconds=7)

    def run_development(self, passing_attempts, expected_reviews, **policy_overrides):
        graph = json.loads((fixture.R/'compiled/development.json').read_text())
        self.assertEqual(graph, compile_xml((fixture.R/'bpmn/development.bpmn').read_text()))
        fixture.Delivery.install(self)
        setting = ('assistant.development', 'worker_policy')
        policy = self.config_fixture.records[setting]
        policy.update(policy_overrides)
        limit = policy['local_attempts_per_review'] * policy['review_rounds']
        f = self.frame()
        f.update(episode_id='episode', assignment={'id':'coding-task'}, backlog_binding={'task_id':'coding-task'},
                 source_request={'url':'https://github.com/team/repo.git','project':'team/repo',
                                 'base_commit':'a'*40,'branch':'biome/test'},
                 build_test_recipe={'commands':[['python3','test_value.py']]},
                 git_mcp_request={'tool':'create_pull_request','schema_digest':assistant.digest({}),
                                  'arguments':{'project':'team/repo','head':'biome/test'}})
        self.app.call('work.create',{'kind':'task','id':'coding-task','title':'Deliver value',
                                     'criteria':['Produces two','Host regression passes']},'task')
        def setup(tx):
            cfg = tx.need('assistant_config','current')
            cfg['gitlab_url'] = 'https://github.com'
            tx.put('assistant_config','current',cfg)
            for name,resource in [('workspace.provision:1','workspace.mac.test'),
                                  ('agent.lmstudio.delegate:1','llm.test')]:
                tx.put('offers',name,{'contract':name,'resource':resource,'state':'ready'})
            run = process.new_run(tx,'assistant.development',{'frame':f},task='coding-task')
            task = tx.need('work','coding-task')
            task.update(state='running',attempts=[run['id']])
            tx.put('work','coding-task',task)
            tx.put('assistant_episodes','episode',{'id':'episode','run_id':run['id'],
                   'task_id':'coding-task','state':'running','epoch':1,'responsibility_id':'r'})
            return run['id']
        run_id = self.execute(setup)
        turns, reviews, takeovers = [], [], []
        state, files = {}, {'value.py':'x = 1'}
        def cap(tx,ctx,frame,key,action,*args,**kw):
            inputs = action['inputs'].get('arguments',{})
            result = {}
            if key == 'development.local_model':
                number = action['inputs']['context']['attempt']
                turns.append(number)
                # A failed local response, repeated read-only/no-op replies and a
                # passing but incomplete candidate must all consume just one turn.
                if number in passing_attempts:
                    text = json.dumps({'action':'write','path':'value.py','content':'x = 1'})
                elif number == 2:
                    return assistant.outcome(frame,'faulted','operation_failed')
                else:
                    text = 'malformed'
                return assistant.outcome(frame,data={'result':{'model':'qwen3.5-9b','text':text}})
            if key == 'workspace_open.provision':
                state.update(id='ws',run_id=inputs['run_id'],generation=0,state='stored',holder=None)
            elif action['contract'] in ('workspace.acquire:1','workspace.handoff:1','workspace.suspend:1'):
                state['holder'] = inputs.get('to_holder',inputs.get('holder')) if 'suspend' not in key and key != 'development.review_park' else None
                state.update(generation=state['generation']+1,state='active' if state['holder'] else 'suspended')
            elif key == 'development.local_write':
                files['value.py'] = base64.b64decode(inputs['data_base64']).decode()
            elif key in ('workspace_open.snapshot','development.test','git_publish.commit'):
                src = {'source_files':files,'source_revision':hashlib.sha256(json.dumps(files,sort_keys=True,separators=(',',':')).encode()).hexdigest()}
                src.update(environment={'id':'ws'},commands=[{'argv':['python3','test_value.py'],'exit_code':0}],tests_passed=True,commit='b'*40)
                result = {'exit_code':0,'stdout':json.dumps(src)}
            elif key == 'git_publish.verify':
                result = {'stdout':'b'*40+'\trefs/heads/biome/test'}
            elif key == 'git_publish.catalog':
                result = {'tools':[{'name':'create_pull_request','inputSchema':{}}]}
            elif key == 'git_publish.review_request':
                self.assertIn('Source — value.py now sets x to 2 | Tests — test_value.py asserts the returned value',
                              inputs['arguments']['body'])
                result = {'structuredContent':{'url':'https://github.com/team/repo/pull/1','head_sha':'b'*40}}
            data = copy.deepcopy(state) if action['contract'] in ('workspace.acquire:1','workspace.handoff:1','workspace.suspend:1','workspace.provision:1') else result
            return assistant.outcome(frame,data={'ok':True,'result':data})
        with patch.object(assistant,'capability',cap):
            for _ in range(1600):
                # Advance the durable one-minute backoff after a failed inference.
                clock = SimpleNamespace(monotonic=lambda:1000+100*_,time=lambda:1800000000+100*_)
                with patch('biomerte.process.time',clock):
                    self.app.tick('site')
                    self.config_fixture.serve(self.app)
                waits = self.app.call('process.waits',{'run':run_id})
                for wait in waits:
                    if wait['state'] != 'open':
                        continue
                    self.assertEqual(wait['to'],'chatgpt')
                    if wait['activity'] == 'review':
                        c = wait['context']
                        reviews.append((c['attempt'],c['owner']))
                        self.assertEqual(c['criteria'],['Produces two','Host regression passes'])
                        self.assertIn('one nonempty string',c['criterion_evidence_format'])
                        ok = c['owner'] == 'chatgpt'
                        reply = {'recommendation':'sign_off' if ok else 'changes','revision':c['candidate_revision'],
                                 'findings':[] if ok else ['The missing implementation must produce two.'],
                                 'criterion_evidence':{'Produces two':{'status':'met','source':'value.py now sets x to 2',
                                                                        'tests':'test_value.py asserts the returned value'},
                                                       'Host regression passes':'test_value.py exited 0'} if ok else {}}
                    else:
                        self.assertEqual(wait['activity'],'development__implement')
                        w = wait['context']['workspace']
                        takeovers.append(len(turns))
                        files['value.py'] = 'x = 2'
                        def edit(tx):
                            tx.put('leases','writer',{'id':'writer','resource':w['resource']})
                            tx.put('actions','real-edit',{'id':'real-edit','contract':'workspace.file.write:1',
                                   'lease':'writer','state':'succeeded','inputs':{'arguments':{
                                    'workspace_id':w['id'],'generation':w['generation'],'holder':w['holder']}},
                                   'result':{'ok':True,'result':{}}})
                        self.execute(edit)
                        reply = {'workspace_id':w['id'],'generation':w['generation'],
                                 'edit_operation':'real-edit','summary':'Implemented the requested result.'}
                    self.app.call('delegation.claim',{'id':wait['id'],'claimant':'worker'},'claim-'+wait['id'])
                    self.app.call('delegation.complete',{'id':wait['id'],'claimant':'worker','result':reply},'answer-'+wait['id'])
                    if len(reviews)==1 and wait['activity']=='review':
                        self.config_fixture.records[setting] = {'local_attempts_per_review': 1,
                                                                'review_rounds': 1, 'retry_seconds': 8,
                                                                'early_candidate_review': not policy['early_candidate_review']}
                        self.app=fixture.Application(self.tmp.name)
                        self.tx=self.app.stores['site']
                r=self.app.call('process.get',{'run':run_id})
                if r['state']!='running' or any(t['at']=='fault' for t in r['tokens']):
                    break
        self.assertEqual(r['state'],'completed',[(t['at'],t['vars'].get('error'),t.get('assistant_wait')) for t in r['tokens']])
        self.assertEqual(r['result']['disposition'],'completed',r['result']['result_code'])
        self.assertEqual(turns, list(range(1, limit + 1)))
        self.assertEqual(reviews, [(attempt, 'local') for attempt in expected_reviews] + [(limit, 'chatgpt')])
        self.assertEqual(takeovers, [limit])
        item=self.execute(lambda tx:tx.need('work','coding-task'))
        self.assertEqual(item['state'],'accepted')
        self.assertIn('Source — value.py now sets x to 2 | Tests — test_value.py asserts the returned value',
                      item['evidence']['Produces two'])
        self.assertIn('test_value.py exited 0',item['evidence']['Host regression passes'])

    def test_review_requires_every_current_criterion_and_exact_revision(self):
        self.app.call('work.create',{'kind':'task','id':'criteria','title':'Two criteria','criteria':['One','Two']},'criteria')
        f=dict(assignment={'id':'criteria'},tested_revision='current',tests_passed=True)
        reply=dict(recommendation='sign_off',revision='current',findings=[],criterion_evidence={'One':'Evidence'})
        with self.assertRaises(Fault):
            self.execute(lambda tx:coding.record_review(tx,f,reply))
        reply['criterion_evidence']['Two']='  '
        with self.assertRaises(Fault):
            self.execute(lambda tx:coding.record_review(tx,f,reply))
        valid={'status':'met','source':'value.py implements x','tests':'test_value.py passed'}
        for invalid in (dict(valid,status='unmet'),dict(valid,tests=' '),dict(valid,source=False),
                        dict(valid,passed=False),{'status':'met'},['looks good']):
            reply['criterion_evidence']['Two']=invalid
            with self.subTest(evidence=invalid), self.assertRaises(Fault):
                self.execute(lambda tx:coding.record_review(tx,f,reply))
        reply['criterion_evidence']['Two']=valid
        for changes in ({'tests_passed':False},{'tested_revision':'different'}):
            with self.assertRaises(Fault):
                self.execute(lambda tx:coding.record_review(tx,dict(f,**changes),reply))
        reply.update(revision='stale',criterion_evidence={'One':'Evidence one','Two':'Evidence two'})
        with self.assertRaises(Fault):
            self.execute(lambda tx:coding.record_review(tx,f,reply))

    def test_durable_delegation_requires_same_writer_then_independent_test(self):
        f=self.frame()
        f.update(workspace_run_id='test-run', workspace={'id':'ws-test','run_id':'test-run',
                 'resource':'workspace.mac.test','state':'suspended','holder':None,'generation':5},
                 source_request={'base_commit':'a'*40}, build_test_recipe={'commands':[['python3','check.py']]},
                 assignment={'id':'work1'},feedback_round=2,local_attempt=5)
        def provider(tx,ctx,frame,key,act):
            args=act['inputs']['arguments']
            holder=args.get('to_holder') or args['holder']
            data=dict(frame['workspace'],state='active',holder=holder,generation=frame['workspace']['generation']+1)
            return assistant.outcome(frame,data=data),data
        with patch.object(workspaces,'execute',side_effect=provider):
            self.execute(lambda tx:workspaces.takeover_stage(tx,self.ctx,f,'grant'))
            access=workspaces.access(f)
            self.assertEqual(access['holder'],'chatgpt-test-run')
            node=copy.deepcopy(json.loads((fixture.R/'compiled/development.json').read_text())['nodes']['development__implement'])
            node.update(next='end',context={'$':'input.context'})
            del node['on_error']
            graph={'inputs':{'context':'obj'},'outputs':node['outputs'],'start':'ask','nodes':{'ask':node,'end':{'type':'end','result':{'$':'implementation_reply'}}}}
            self.app.call('process.publish',{'name':'takeover-check','graph':graph},'takeover-publish')
            run=self.app.call('process.start',{'name':'takeover-check','inputs':{'context':f['takeover_context']}},'takeover-start')
            self.app.tick('site')
            wait=self.execute(lambda tx:next(w for w in tx.rows('waits') if w['run']==run['id']))
            self.assertEqual(wait['to'],'chatgpt')
            self.assertEqual(wait['context']['workspace']['generation'],access['generation'])
            self.app=fixture.Application(self.tmp.name);self.tx=self.app.stores['site']
            self.app.tick('site')
            self.assertEqual(self.execute(lambda tx:[w['id'] for w in tx.rows('waits') if w['run']==run['id']]),[wait['id']])
            with tempfile.TemporaryDirectory() as folder:
                root=Path(folder)
                subprocess.run(['git','init','-q',folder],check=True)
                (root/'check.py').write_text('from value import x\nassert x == 2\n')
                (root/'value.py').write_text('x = 1\n')
                subprocess.run(['git','add','.'],cwd=root,check=True)
                subprocess.run(['git','-c','user.name=test','-c','user.email=t@example.org','commit','-qm','base'],cwd=root,check=True)
                spec={'root':folder,'_test_root':True,**f['build_test_recipe'],'environment':{'id':'ws-test'}}
                self.assertFalse(runner.run(spec)['tests_passed'])
                (root/'value.py').write_text('x = 2\n')
                receipt={'workspace_id':'ws-test','generation':access['generation'],'edit_operation':'implement-edit','summary':'Corrected x.'}
                def store_edit(tx,generation):
                    tx.put('leases','writer-lease',{'id':'writer-lease','resource':'workspace.mac.test'})
                    tx.put('actions','implement-edit',{'id':'implement-edit','lease':'writer-lease','contract':'workspace.file.write:1',
                         'state':'succeeded','inputs':{'arguments':dict(access,generation=generation)},'result':{'ok':True,'result':{}}})
                self.execute(lambda tx:store_edit(tx,5))
                with self.assertRaises(Fault):
                    self.execute(lambda tx:workspaces.takeover_receipt(tx,self.ctx,f,receipt))
                self.execute(lambda tx:store_edit(tx,6))
                self.app.call('delegation.claim',{'id':wait['id'],'claimant':'test-writer'},'claim')
                self.app.call('delegation.complete',{'id':wait['id'],'claimant':'test-writer','result':receipt},'reply')
                final=fixture.Delivery.run_to_terminal(self,run['id'])
                self.assertEqual(final['state'],'completed',final['result'])
                reply=final['result']
                f=self.execute(lambda tx:workspaces.takeover_receipt(tx,self.ctx,f,reply))
                self.execute(lambda tx:workspaces.takeover_stage(tx,self.ctx,f,'reclaim'))
                self.assertEqual(workspaces.access(f)['holder'],'episode-test-run')
                self.assertGreater(workspaces.access(f)['generation'],receipt['generation'])
                evidence=runner.run(spec)
                f['last_result']={'exit_code':0,'stdout':json.dumps(evidence)}
                self.execute(lambda tx:assistant.local_stage(tx,self.ctx,f,'development','evidence'))
                self.assertTrue(f['tests_passed'])
                self.assertEqual(f['local_attempt'],5)
                self.assertEqual(f['tested_revision'],evidence['source_revision'])

    def test_large_repo_review_patch_reconstructs_tested_tree(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);subprocess.run(['git','init','-q',folder],check=True)
            (root/'asset').write_bytes(bytes(range(256))*50)
            subprocess.run(['git','add','asset'],cwd=root,check=True)
            subprocess.run(['git','-c','user.name=test','-c','user.email=t@example.org','commit','-qm','base'],cwd=root,check=True)
            base=runner.git(root,'rev-parse','HEAD').decode().strip()
            (root/'new').write_text('new\n')
            candidate=runner.snapshot(root,base)
            self.assertEqual(set(candidate['source_files']),{'git_tree'})
            compact=self.execute(lambda tx:workspaces.compact_source(tx,self.ctx,candidate))
            self.assertEqual(compact['patch']['base_commit'],base)
            self.assertTrue(compact['patch']['chunks'])
            self.assertIn('+new',compact['patch']['preview'])
            self.assertEqual(runner.git(root,'diff','--cached'),b'')
            tested=runner.run({'root':folder,'_test_root':True,'base_commit':base,'commands':[['git','status','--short']]})
            done=runner.run({'root':folder,'_test_root':True,'base_commit':base,'mode':'commit',
                             'expected_revision':tested['source_revision'],'message':'deliver'})
            self.assertEqual(done['source_revision'],tested['source_revision'])
            self.assertEqual(runner.git(root,'rev-parse','HEAD^{tree}').decode().strip(),compact['patch']['tree'])

    def test_native_acceptance_needs_exact_pr_and_preserves_sequence(self):
        self.app.call('work.create',{'kind':'task','id':'one','title':'Implement','criteria':['Host regression passes']},'one')
        self.app.call('work.create',{'kind':'task','id':'two','title':'Next PR','sequence_dependencies':['one']},'two')
        def check(tx):
            item=tx.need('work','one')
            item.update(state='review',attempts=['run-one'])
            tx.put('work','one',item)
            tx.put('assistant_acceptances','ep',{'episode_id':'ep'})
            ep={'id':'ep','task_id':'one'}
            publication={'verified':True,'commit':'a'*40,'source_revision':'candidate',
                         'review_receipt':{'structuredContent':{'url':'https://github.com/team/repo/pull/1','head_sha':'b'*40}}}
            frame={'tested_revision':'candidate','review':{'revision':'candidate','recommendation':'sign_off'},
                   'tests_passed':True,'publication':publication}
            run={'id':'run-one','result':{'frame':frame,'disposition':'completed'}}
            workspaces.settle_native_work(tx,self.ctx,ep,run)
            self.assertEqual(tx.need('work','one')['state'],'review')
            self.assertFalse(selectable_work(tx,tx.need('work','two')))
            publication['review_receipt']['structuredContent']['head_sha']='a'*40
            workspaces.settle_native_work(tx,self.ctx,ep,run)
            self.assertEqual(tx.need('work','one')['state'],'accepted')
            self.assertIn('run-one',tx.need('work','one')['evidence']['Host regression passes'])
            self.assertTrue(selectable_work(tx,tx.need('work','two')))
        self.execute(check)
