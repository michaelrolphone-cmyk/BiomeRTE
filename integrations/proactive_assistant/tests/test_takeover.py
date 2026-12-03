import copy
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import test_delivery as fixture
from biomerte import assistant_support as assistant, assistant_workspace_runner as runner
from biomerte import assistant_workspaces as workspaces
from biomerte import process
from biomerte.assistant_routing import select, selectable_work
from biomerte.store import Fault


class Takeover(unittest.TestCase):
    setUp = fixture.Delivery.setUp
    tearDown = fixture.Delivery.tearDown
    execute = fixture.Delivery.execute
    frame = fixture.Delivery.frame

    def test_three_reviews_and_fifteen_local_attempts(self):
        graph = json.loads((fixture.R / 'compiled/development.json').read_text())['nodes']
        frame = {'local_attempt': 0, 'feedback_round': 0}
        def next_node(gateway):
            index = select('development', gateway, frame, {}, None)
            return graph['development__'+gateway+'_select']['cases'][index]['to']
        for round_index in range(3):
            for attempt in range(1, 6):
                frame['local_attempt'] = attempt
                self.assertEqual(next_node('attempts'), 'development__'+('review_park' if attempt==5 else 'resume'))
            frame.update(review={'recommendation':'sign_off','revision':'old'},
                         candidate_revision='new', tested_revision='new', tests_passed=True)
            self.assertEqual(next_node('eligible'), 'development__rounds')
            self.assertEqual(next_node('rounds'), 'development__'+('reset' if round_index<2 else 'grant'))
            frame['feedback_round'] += 1
        frame['implementation_owner'] = 'chatgpt'
        self.assertEqual(next_node('attempts'),'development__grant')
        self.assertEqual(next_node('rounds'),'development__grant')
        frame['review']['revision']='new'
        self.assertEqual(next_node('eligible'),'development__publish')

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
