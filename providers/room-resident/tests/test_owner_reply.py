import unittest
from unittest.mock import patch
import brain
import phone_tasks

class OwnerReply(unittest.TestCase):
    def setUp(self):
        self.task=dict(id='live',request=2,status='active')
        self.obs=dict(ownerReadThrough=2,available=dict(phone=['tap'],text=[]),
                      conversation=[dict(id=2,text='Make friends on TikTok',**{'from':'owner'})],
                      phoneTask=self.task)

    def test_reply_then_resume(self):
        with patch.object(brain,'_infer',return_value=dict(text='I’ll look.')) as infer:
            action=brain.choose(dict(model='local',slot=False),self.obs)
        self.assertEqual(infer.call_args.args[4],'reply')
        self.assertEqual(action['action'],'text')
        state=dict(phoneTask=self.task.copy())
        phone_tasks.begin(state,action,action,None,1)
        phone_tasks.finish(state,action,2,None)
        self.assertEqual(state['phoneTask'],self.task)
        self.obs['conversation'].append({'from':'resident','id':3})
        with patch.object(phone_tasks,'next_step',return_value=dict(action='phone',target='tap')):
            self.assertEqual(brain.choose({},self.obs)['action'],'phone')

    def test_receipt_required(self):
        self.assertFalse(brain.reply_due(dict(self.obs,unread=True)))
        self.assertFalse(brain.reply_due(dict(self.obs,ownerReadThrough=1)))
        self.assertFalse(brain.reply_due(dict(self.obs,available={})))
        self.obs['conversation'][0]['from']='coach'
        self.assertFalse(brain.reply_due(self.obs))

    def test_cancelled_task_does_not_discard_reply(self):
        from types import SimpleNamespace
        world=SimpleNamespace(s=dict(phoneTask=dict(id='old',status='cancelled',updated=4)))
        version=brain.task_version(world)
        self.obs.pop('phoneTask')
        self.assertTrue(brain.reply_due(self.obs))
        self.assertEqual(version,brain.task_version(world))
        world.s['phoneTask']['id']='new'
        self.assertNotEqual(version,brain.task_version(world))
