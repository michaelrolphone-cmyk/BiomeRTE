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

    def test_missing_item_does_not_replace_ordinary_reply(self):
        self.obs['purpose']=dict(specificTarget=True,targetVerified={},verified={'like':2})
        self.obs['conversation'][0]['text']='Can you try a different approach?'
        reply=dict(text="Yes, I’ll try a different approach.",feedFeedback='')
        check=dict(requested_report='none',draft_claims_result=False,draft_recipient='owner')
        with patch.object(brain,'_infer',side_effect=[reply,dict(intent='conversation',excerpt=''),check]):
            action=brain.owner_reply(dict(model='local',slot=False),self.obs,object())
        self.assertEqual(action['text'],"Yes, I’ll try a different approach.")

    def check_reply(self, report, claims, owner, draft, goal=None):
        goal=goal or dict(specificTarget=True,targetVerified={},verified={'like':2})
        with patch.object(brain,'_infer',side_effect=[dict(intent='report' if report!='none' else 'conversation',excerpt=owner),
                                                        dict(requested_report=report,draft_claims_result=claims,draft_recipient='owner')]):
            return brain.check_message('local',{},None,goal,self.task,owner,draft)

    def test_unsolicited_claim_never_becomes_item_report(self):
        answer=self.check_reply('none',True,'How are you?','I liked three posts.')
        self.assertNotIn('liked',answer)
        self.assertNotIn('specific item',answer)

    def test_assignment_and_item_reports_use_separate_ledgers(self):
        draft='I followed and commented on three videos.'
        answer=self.check_reply('assignment',True,'How is the assignment going?',draft)
        self.assertIn('2 likes',answer)
        self.assertNotIn('followed',answer)
        self.assertNotIn('commented',answer)
        answer=self.check_reply('item',True,'Did you like that specific clip?',draft)
        self.assertIn('specific item',answer)
        self.assertNotIn('2 likes',answer)

    def test_unknown_item_never_borrows_active_ledger(self):
        answer=self.check_reply('unresolved',True,'What about that other clip?','I liked it.')
        self.assertIn('Which item',answer)
        self.assertNotIn('2 likes',answer)

    def test_checker_parse_failure_does_not_send_draft_or_item_report(self):
        import json
        with patch.object(brain,'_infer',side_effect=json.JSONDecodeError('invalid','',0)):
            answer=brain.check_message('local',{},None,dict(specificTarget=True),self.task,
                                       'Hello','I already followed three accounts.')
        self.assertNotIn('followed',answer)
        self.assertNotIn('specific item',answer)

    def test_live_repro_other_person_instruction_cannot_trigger_result_report(self):
        owner='Text her and ask questions to get to know her'
        draft='Hey! Since you are back on the screen, I just had to text. How is your day?'
        with patch.object(brain,'_infer',side_effect=[
            dict(intent='instruction',excerpt=''),
            dict(requested_report='item',draft_claims_result=True,draft_recipient='other'),
        ]) as infer:
            answer=brain.check_message('local',{},None,dict(specificTarget=True),self.task,owner,draft)
        self.assertNotIn('specific item',answer)
        self.assertNotIn('your day',answer)
        self.assertNotIn('sent',answer)
        self.assertIn('asking me to do',answer)
        infer.assert_called_once()
        self.assertEqual(infer.call_args.args[3],dict(owner=owner))

    def test_report_requires_an_exact_owner_excerpt(self):
        with patch.object(brain,'_infer',side_effect=[
            dict(intent='report',excerpt='What did you actually send?'),
            dict(requested_report='item',draft_claims_result=False,draft_recipient='owner'),
        ]):
            answer=brain.check_message('local',{},None,dict(specificTarget=True),self.task,
                                       'Can you try that now?', 'I will try that.')
        self.assertEqual(answer,'I will try that.')

    def test_unsolicited_text_cannot_call_the_result_reporter(self):
        with patch.object(brain,'_infer',return_value=dict(requested_report='item',
                    draft_claims_result=True,draft_recipient='owner')) as infer:
            answer=brain.check_message('local',{},None,dict(specificTarget=True),self.task,'','I finished it.')
        infer.assert_called_once()
        self.assertNotIn('specific item',answer)
        self.assertNotIn('finished',answer)
