import base64,json,unittest
from types import SimpleNamespace
from unittest.mock import patch
import brain,phone_control as android,purpose

def node(label,x,y,editable=False,focused=False):
    return dict(label=label,x=x,y=y,editable=editable,focused=focused)

def ui(package,nodes):
    return dict(package=package,nodes=nodes,device='play',sensitive=False,blocked='',physical=False,
                apps=[package],catalog=[],internet=True)

def item(kind,author,content,x,y,evidence='explicit_sender',cue='Visible sender association',anchors=None,speaker=''):
    return dict(kind=kind,author=author,content=content,x=x,y=y,evidence=evidence,cue=cue,anchors=anchors or [],speaker=speaker)

def result(items,order='top_to_bottom',surface='thread',thread='Chat'):
    return dict(surface=surface,thread=thread,order=order,items=items)

class ConversationViewTest(unittest.TestCase):
    def test_direct_thread_sticker_status_and_prior_outgoing(self):
        u=ui('com.example.direct',[node('Chat',400,80),node('Profile thought',410,110),
            node('Will you be my friend',780,450),node('Seen',900,470),node('Message...',400,900,True,True)])
        r=android.conversation_observation(result([
            item('status','other','Profile thought',410,110),
            item('text','self','Will you be my friend',780,450,'delivery_receipt','Seen beside outgoing bubble',[2,3]),
            item('sticker','other','Of course',260,700,'sender_avatar','Avatar beside received sticker'),
        ]),u)
        self.assertEqual([i['author'] for i in r['items']],['none','self','other'])
        self.assertEqual(r['latestIncoming']['kind'],'sticker')
        self.assertEqual(r['replyCandidate']['content'],'Of course')
        self.assertEqual(r['latestIncoming']['support'],'screen_only')

    def test_reverse_alignment_and_reverse_timeline(self):
        u=ui('org.example.rtl',[node('Chat',400,80),node('Me',200,690),node('My message',180,730),
                                node('Rina',770,400),node('Yes',780,430)])
        r=android.conversation_observation(result([
            item('text','self','My message',180,730,'explicit_sender','Me label on left',[1,2]),
            item('text','other','Yes',780,430,'explicit_sender','Rina name on right',[3,4],'Rina')
        ],order='bottom_to_top'),u)
        self.assertEqual(r['replyCandidate']['speaker'],'Rina')
        self.assertEqual(r['latestIncoming']['x'],780)

    def test_group_current_and_quoted_messages_distinct(self):
        u=ui('org.example.group',[node('Chat',400,80),node('Alex',180,200),node('First thought',300,230),
                                  node('Sam',250,450),node('My answer',800,700)])
        r=android.conversation_observation(result([
            item('text','other','First thought',300,230,anchors=[1,2],speaker='Alex'),
            item('quoted','other','First thought',200,440,anchors=[1],speaker='Alex'),
            item('text','other','I agree',250,480,anchors=[3],speaker='Sam'),
            item('text','self','My answer',800,700,'delivery_receipt','Delivery icon',[4])
        ]),u)
        self.assertEqual(r['items'][1]['author'],'none')
        self.assertEqual(r['latestIncoming']['speaker'],'Sam')
        self.assertEqual(r['latestTurn']['author'],'self')
        self.assertIsNone(r['replyCandidate'])

    def test_alignment_and_editor_not_authorship(self):
        u=ui('org.example.messages',[node('Draft reply',400,900,True,True),node('Older message',750,300)])
        r=android.conversation_observation(result([
            item('text','other','Draft reply',400,900,anchors=[0]),
            item('text','self','Older message',750,300,'alignment_only','right side',[1]),
        ]),u)
        self.assertEqual(r['items'][0]['kind'],'draft')
        self.assertEqual(r['items'][1]['author'],'unknown')
        self.assertIsNone(r['latestIncoming'])
        self.assertIsNone(r['replyCandidate'])

    def test_ambiguous_latest_turn_and_stale_or_nonthread(self):
        u=ui('org.example.readonly',[])
        r=android.conversation_observation(result([item('text','other','hello',250,180),
            item('text','other','new?',300,800,'unknown','')]),u)
        self.assertIsNone(r['latestIncoming'])
        self.assertIsNone(r['replyCandidate'])
        self.assertEqual(android.conversation_observation(result([item('text','other','fake',200,800)],surface='not_thread'),u)['items'],[])
        for package in ('com.example.direct','org.example.group','com.example.forum','org.example.readonly'):
            self.assertTrue(android.conversation_candidate(ui(package,[]),{},dict(status='active',mode='general')))
        self.assertFalse(android.conversation_candidate(dict(u,sensitive=True),{},dict(status='active',mode='general')))

    def test_perception_has_isolated_frame_and_no_owner_or_task_context(self):
        cfg=dict(model='local',slot=False,vision=True)
        service=SimpleNamespace(data=None)
        u=ui('org.example.readonly',[node('Chat',400,80)])
        output=result([item('text','other','Hello',200,400)])
        with patch.object(brain,'_complete',return_value=output) as call:
            r=brain.sense_conversation(cfg,u,b'fake_screenshot',service)
            same=brain.sense_conversation(cfg,u,b'fake_screenshot',service)
            self.assertEqual(r,same);self.assertEqual(call.call_count,1)
            brain.sense_conversation(cfg,u,b'changed_frame',service)
            self.assertEqual(call.call_count,2)
        payload=call.call_args_list[0].args[0]
        content=payload['messages'][1]['content']
        self.assertEqual(set(json.loads(content[0]['text'])),{'controls'})
        self.assertEqual(content[1]['type'],'image_url')
        self.assertEqual(payload['response_format']['json_schema']['name'],'conversation_view')

    def test_header_only_thread_retries_timeline_without_previous_output(self):
        cfg=dict(model='local',slot=False,vision=True)
        u=ui('org.example.group',[node('Chat',400,80),node('Group announcement',400,130),
                                 node('Sam',300,410),node('Hello group',300,440)])
        header=result([item('status','none','Group announcement',400,130)])
        actual=result([item('text','other','Hello group',300,440,anchors=[2,3],speaker='Sam')])
        with patch.object(brain,'_complete',side_effect=[header,actual]) as calls:
            observed=brain.sense_conversation(cfg,u,b'fake_screen')
        self.assertEqual(calls.call_count,2)
        self.assertEqual(observed['replyCandidate']['content'],'Hello group')
        self.assertNotIn('Group announcement',calls.call_args_list[1].args[0]['messages'][0]['content'])
        self.assertIn('scrollable message timeline',calls.call_args_list[1].args[0]['messages'][0]['content'])

    def test_plan_and_actuator_receive_external_conversation_observation(self):
        u=ui('org.example.chat',[node('Chat',400,80),node('Hi',220,500),
            node('Message...',400,900,True,True)])
        view=android.conversation_observation(result([item('text','other','Hi',220,500,anchors=[1])]),u)
        g=dict(purpose.fresh(),goal='Reply to friend',assignment=dict(goal='Reply to friend',ids=[7]),
               ids=[7],instructions=['Reply to friend'],incoming=[],tests=['Reply delivered'])
        obs=dict(purpose=g,available=dict(phone=['tap','type','back'],wait=[]),phoneHeld=True,
                 phoneTask=dict(request=7,status='active',mode='general',requestText='Reply to friend'),
                 externalConversation=view,android=u,ownerReadThrough=7)
        proposed=dict(change='continue',goal='Reply to friend',steps=['Type a reply'],tests=['Reply delivered'],checks=[],result='proceed',gap='',next='phone')
        cfg=dict(model='local',slot=False,vision=True,personality='')
        with patch.object(brain,'_complete',side_effect=[proposed,dict(approve=True,condition='Focused editor')]) as calls:
            _,ok,_=brain.deliberate(cfg,obs,None,None,b'fake_png')
            self.assertTrue(ok)
        for call in calls.call_args_list:
            payload=call.args[0];content=json.loads(payload['messages'][1]['content'][0]['text'])
            self.assertEqual(content['externalConversation']['replyCandidate']['content'],'Hi')
        obs['purpose']=dict(g,phase='act',next='phone')
        with patch.object(brain,'_complete',return_value=dict(action='phone',target='type',intent='Reply',text='Nice to hear from you')) as call:
            a=brain.choose(cfg,obs,screen=b'fake_png')
        payload=call.call_args.args[0]
        content=json.loads(payload['messages'][1]['content'][0]['text'])
        self.assertIn('externalConversation',content)
        self.assertEqual(a['input']['text'],'Nice to hear from you')
        self.assertEqual(a['text'],'') # not a Room message

if __name__=='__main__':unittest.main()
