import copy
import json
import unittest

import test_delivery as fixture
from biomerte import assistant_backlog as backlog, assistant_routing, assistant_support as assistant, process
from biomerte.store import Fault


class EnrolledBacklog(unittest.TestCase):
    setUp = fixture.Delivery.setUp
    tearDown = fixture.Delivery.tearDown
    execute = fixture.Delivery.execute
    frame = fixture.Delivery.frame
    install = fixture.Delivery.install
    r = fixture.Delivery.r

    def prepare(self):
        self.install()
        self.r()
        self.app.call('assistant.configure', {'definition': dict(fixture.CFG, gitlab_url='https://github.com')}, 'github')
        self.app.call('assistant.enroll_backlog', {'id': 'r', 'projects': ['team/project']}, 'enroll')
        body = json.loads((fixture.R/'coding-task-example.json').read_text())
        body.pop('note')
        body['source_request']['base_commit'] = 'a'*40
        body['goal'] = {'description': 'Make the example work'}
        key = 'assistant.task.t'
        self.rev = self.app.call('knowledge.put', {'key': key, 'body': body}, 'inputs')['rev']
        self.app.call('work.create', {'kind': 'task', 'id': 't', 'title': 'Example',
                      'criteria': ['The example works'], 'context': [key+'@'+self.rev]}, 'task')
        self.item = self.app.call('work.update', {'id': 't', 'revision': 1, 'changes': {'assigned': 'r'}}, 'assign')
        self.body = body

        def reserve(tx):
            r = tx.need('assistant_responsibilities', 'r')
            r.update(episode_revision=tx.need('definitions', 'assistant.reasoning')['rev'], episode_definition='assistant.reasoning')
            tx.put('assistant_responsibilities', 'r', r)
            tx.put('assistant_assignment', 't', {'task': 't', 'epoch': 1, 'cycle': 'cycle'})
            ctx = self.ctx
            ctx.workflow.update(name='assistant.lifecycle', revision=tx.need('definitions','assistant.lifecycle')['rev'])
            f = dict(self.frame(), episode_id='dispatch', responsibility_id='r', owner_epoch=1,
                     cycle_id='cycle', assignment=self.item, capability_snapshot=['irrelevant previous inventory'])
            assistant.before(tx, ctx, 'lifecycle', 'dispatch', f)
            return tx.rows('assistant_background')[0]['run_id']
        self.dispatch = self.execute(reserve)

    def run_dispatch(self):
        self.prepare()
        for _ in range(40):
            self.execute(lambda tx: process.tick(tx, self.ctx))
            run = self.app.call('process.get', {'run': self.dispatch})
            if run['state'] != 'running':
                break
        self.assertEqual(run['result']['disposition'], 'completed', run['result'].get('data'))
        self.episode = run['result']['data']
        self.run_id = self.episode['run_id']

    def test_real_dispatch_enters_development_once_without_inference_or_human(self):
        self.run_dispatch()
        for _ in range(35):
            self.execute(lambda tx: process.tick(tx, self.ctx))
            if self.execute(lambda tx: any(r['name']=='assistant.development' for r in tx.rows('runs'))):
                break
        def check(tx):
            self.assertEqual(len(tx.rows('assistant_episodes')), 1)
            self.assertEqual(tx.need('work','t')['attempts'], [self.run_id])
            self.assertEqual(tx.need('work','t')['state'], 'running')
            children = [r['name'] for r in tx.rows('runs') if r['parent']==self.run_id]
            self.assertEqual(children, ['assistant.development'])
            self.assertEqual(tx.rows('decisions'), [])
            self.assertFalse(any(a['contract']=='agent.lmstudio.delegate:1' for a in tx.rows('actions')))
            self.assertEqual(self.episode['backlog_binding']['input_revision'],self.rev)
        self.execute(check)

    def test_revalidate_immutable_inputs_and_true_episode_lineage(self):
        self.run_dispatch()
        def check(tx):
            run = tx.need('runs', self.run_id)
            ctx = self.ctx
            ctx.workflow.update(run_id=run['id'], revision=run['rev'], name=run['name'])
            f = tx.need('assistant_frames', self.episode['id'])
            f['workspace_run_id'] = run['id']
            self.assertEqual(backlog.bound_input(tx,ctx,f),self.body)
            self.assertNotIn('capability_snapshot',f)
            for key in backlog.CODING_FIELDS:
                wrong = dict(f,**{key:{'forged':True}})
                with self.subTest(key=key),self.assertRaises(Fault):
                    backlog.bound_input(tx,ctx,wrong)
            item = tx.need('work','t')
            item['assigned']='chatgpt'
            tx.put('work','t',item)
            with self.assertRaises(Fault):
                backlog.bound_input(tx,ctx,f)
            f['implementation_owner']='chatgpt'
            self.assertEqual(backlog.bound_input(tx,ctx,f),self.body)
            other = process.new_run(tx,'assistant.reasoning',{'frame':f})
            ctx.workflow.update(run_id=other['id'],revision=other['rev'])
            with self.assertRaises(Fault):
                backlog.bound_input(tx,ctx,f)
        self.execute(check)

    def test_unassigned_or_other_assignee_is_outside_enrolled_backlog(self):
        self.prepare()
        def check(tx):
            for item in [dict(self.item,id='other',assigned=''),dict(self.item,id='other',assigned='different')]:
                self.assertFalse(assistant_routing.selectable_work(tx,item,'r'))
            self.assertTrue(assistant_routing.selectable_work(tx,dict(self.item,id='other'),'r'))
            policy=tx.need('assistant_backlog_policies','r')
            with self.assertRaises(Fault):
                backlog.input_revision(tx,policy,dict(self.item,context=[]))
            wrong=copy.deepcopy(self.body)
            wrong['source_request'].update(url='https://github.com/team/other.git',project='team/other')
            with self.assertRaises(Fault):
                backlog.validate_input(tx,policy,self.item,wrong)
        self.execute(check)
