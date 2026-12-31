import base64,json,unittest
from types import SimpleNamespace
from unittest.mock import patch
import brain,phone_control as android,purpose,phone_tasks as tasks

def node(label,x,y,editable=False,focused=False):
    return dict(label=label,x=x,y=y,editable=editable,focused=focused)

def ui(package,nodes):
    return dict(package=package,nodes=nodes,device='play',sensitive=False,blocked='',physical=False,
                apps=[package],catalog=[],internet=True)

def item(kind,author,content,x,y,evidence='explicit_sender',cue='Visible sender association',anchors=None,speaker='',region=None):
    if region is None:region='timeline' if kind in android.CONVERSATION_EVENTS or kind in ('quoted','receipt') else 'composer' if kind=='draft' else 'accessory' if kind=='suggestion' else 'header'
    return dict(kind=kind,region=region,author=author,content=content,x=x,y=y,evidence=evidence,cue=cue,anchors=anchors or [],speaker=speaker)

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

    def test_named_partner_group_corrects_contradictory_self_and_unknown_order(self):
        # De-identified geometry and contradictory attribution from a real
        # observed conversation; repeat with named participants and reversed layout.
        for package,friend in (('org.example.chat','Friend A'),('net.example.messages','Friend B')):
            for reverse in (False,True):
                yy=lambda y:1000-y if reverse else y
                nodes=[node('Editor',333,yy(916),True),node(friend,326,yy(80)),
                       node('First reply',342,yy(385)),node('Correction',355,yy(498)),
                       node('Shared card',383,yy(710)),node(friend,72,yy(847))]
                u=ui(package,nodes)
                rows=[item('text','self','First reply',340,yy(385),'sender_avatar',friend,[5],'self'),
                      item('text','self','Correction',355,yy(498),'sender_avatar',friend,[5],'self'),
                      item('attachment','self','Shared card',382,yy(650),'sender_avatar',friend,[5],'self'),
                      item('text','self','Shared card',345,yy(710),'sender_avatar',friend,[4],'self')]
                r=android.conversation_observation(result(rows,order='unknown',thread=friend),u)
                self.assertEqual([i['author'] for i in r['items']],['other']*4)
                self.assertEqual(r['order'],'bottom_to_top' if reverse else 'top_to_bottom')
                self.assertEqual(r['replyCandidate']['content'],'Shared card')
                self.assertEqual(r['replyCandidate']['speaker'],friend)
                # Header alone cannot justify either sender or chronology.
                unsupported=[dict(row,anchors=[1]) for row in rows]
                r=android.conversation_observation(result(unsupported,order='unknown',thread=friend),u)
                self.assertEqual([i['author'] for i in r['items']],['unknown']*4)
                self.assertEqual(r['order'],'unknown')
                self.assertIsNone(r['replyCandidate'])
                # A purported counterpart anchor on the far opposite side
                # of the screen cannot turn an unrelated outgoing bubble
                # into a received one; the contradictory claim is unknown.
                far=item('text','self','Unrelated bubble',900,yy(498),'sender_avatar',friend,[5],'self')
                r=android.conversation_observation(result([far],order='unknown',thread=friend),u)
                self.assertEqual(r['items'][0]['author'],'unknown')
                self.assertIsNone(r['replyCandidate'])
                # A real outgoing receipt breaks the same-cue group.
                rows[2]=item('text','self','My response',850,yy(650),'delivery_receipt','Visible receipt',[4],'self')
                r=android.conversation_observation(result(rows,order='unknown',thread=friend),u)
                self.assertEqual(r['items'][2]['author'],'self')
                self.assertEqual(r['items'][3]['author'],'unknown')
                self.assertIsNone(r['replyCandidate'])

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

    def test_structural_feed_collection_media_and_real_chat_are_distinct(self):
        def action(label,x,y,b,selected=False):
            return dict(node(label,x,y),bounds=b,clickable=True,selected=selected)
        for pkg in ('org.example.media','com.example.app','net.example.other'):
            nav=[action(str(i),100+200*i,930,[200*i,897,200*(i+1),962],selected=i==0) for i in range(5)]
            rail=[action('role'+str(i),925,330+i*85,[850,305+i*85,1000,355+i*85]) for i in range(5)]
            media=[action('opaque',500,470,[0,0,1000,940])]
            feed=ui(pkg,nav+rail+media+[node('feed title',400,145)])
            false_thread=result([item('status','none','feed title',400,145)],thread='feed title')
            self.assertEqual(android.conversation_observation(false_thread,feed)['surface'],'feed')
            with patch.object(brain,'_complete') as call:
                self.assertEqual(brain.sense_conversation(dict(model='local',slot=False,vision=True),feed,b'frame A')['surface'],'feed')
                self.assertEqual(brain.sense_conversation(dict(model='local',slot=False,vision=True),feed,b'frame B')['surface'],'feed')
                call.assert_not_called()
            player=ui(pkg,rail+media)
            self.assertEqual(android.surface_structure(player)['surface'],'media')
            collection=ui(pkg,nav+[node('0',400,120),node('Person A',300,360),node('Sent yesterday',300,400)])
            self.assertEqual(android.surface_structure(collection)['surface'],'collection')
            # Actual received media, no composer (read-only), no independent
            # side action rail: still a conversation.
            readonly=ui(pkg,[node('Friend A',330,80),action('Video attachment',300,440,[100,220,530,650])])
            v=result([item('attachment','other','Video attachment',300,440,anchors=[1])],thread='Friend A')
            self.assertIsNone(android.surface_structure(readonly))
            self.assertEqual(android.conversation_observation(v,readonly)['replyCandidate']['kind'],'attachment')
            # Comments genuinely layered over playback must be inspectable
            # even when their composer is currently hidden.
            overlay=ui(pkg,nav+rail+media+[action('panel',500,680,[0,440,1000,920]),
               action('person one',300,530,[220,490,650,570]),action('person two',300,700,[220,660,650,740])])
            self.assertIsNone(android.surface_structure(overlay))
            editable=ui(pkg,overlay['nodes']+[node('Reply',400,880,True,True)])
            self.assertIsNone(android.surface_structure(editable))
            comment=result([item('text','other','I agree',300,530)],thread='Comments')
            self.assertEqual(android.conversation_observation(comment,editable)['replyCandidate']['content'],'I agree')

    def test_header_only_nonthread_cannot_be_validated_and_retry_is_bounded(self):
        cfg=dict(model='local',slot=False,vision=True)
        service=SimpleNamespace(data=None)
        u=ui('org.example.readonly',[node('Chat',400,80),node('Announcement',400,130),
             node('Person A',320,410),node('Previous text',320,440)])
        no_turn=result([item('status','none','Announcement',400,130)])
        with patch.object(brain,'_complete',return_value=no_turn) as calls:
            first=brain.sense_conversation(cfg,u,b'frame A',service)
            second=brain.sense_conversation(cfg,u,b'frame B',service)
            self.assertEqual(first['surface'],'uncertain')
            self.assertEqual(second['surface'],'uncertain')
            self.assertEqual(calls.call_count,3)  # only one extra pass for a stable layout
            other=ui('org.example.different',u['nodes'])
            self.assertEqual(brain.sense_conversation(cfg,other,b'frame C',service)['surface'],'uncertain')
            self.assertEqual(calls.call_count,5)
        empty=ui('org.example.chat',[node('Chat',400,80),node('Message',400,900,True,True)])
        self.assertEqual(android.conversation_observation(result([]),empty)['surface'],'thread')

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

    def test_pending_exact_visible_candidate_prioritized_without_expected_author(self):
        cfg=dict(model='local',slot=False,vision=True)
        for reverse in (False,True):
            yy=lambda y:1000-y if reverse else y
            u=ui('org.example.chat',[node('Rina',400,80),node('Message',333,yy(486),True,True),
                 node('Timestamp',500,yy(277)),node('A genuine message',624,yy(377))])
            u['surface']='observed-native-surface'
            pending=dict(package=u['package'],surface=u['surface'],key=tasks.label_hash('A genuine message'),
                         composerAnchors=tasks.composer_anchors(u),cleared=True,newLabel=True,before=0)
            row=item('text','self','A genuine message',624,yy(377),'grouping','Distinct outgoing group contrasted with incoming avatar',[3],speaker='self')
            with patch.object(brain,'_complete',return_value=result([row],order='bottom_to_top' if reverse else 'top_to_bottom',thread='Rina')) as calls:
                observed=brain.sense_conversation(cfg,u,b'frame',pending=pending)
                body=calls.call_args.args[0]
                data=json.loads(body['messages'][1]['content'][0]['text'])
                self.assertEqual(data['inspectVisibleCandidate']['label'],'A genuine message')
                self.assertNotIn('author',data['inspectVisibleCandidate'])
                self.assertEqual(observed['latestTurn']['author'],'self')
                self.assertIn('NOT proof',body['messages'][0]['content'])
            with patch.object(brain,'_complete',return_value=result([row])) as calls:
                brain.sense_conversation(cfg,dict(u,surface='different-native-surface'),b'frame',pending=pending)
                self.assertNotIn('inspectVisibleCandidate',json.loads(calls.call_args.args[0]['messages'][1]['content'][0]['text']))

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

    def test_composer_accessory_suggestions_and_mislocated_draft_are_not_turns(self):
        for package in ('com.example.chat','org.example.group','org.example.messaging'):
            u=ui(package,[node('Friend',250,90),node('Hr',330,490,True,True),node('Send',905,490),
                          node('Sticker panel',480,375)])
            r=android.conversation_observation(result([
                item('sticker','other','Of course',300,190,'sender_avatar','friend avatar beside sticker',speaker='Friend'),
                item('image','other','purple cat GIF',670,370,'sender_avatar','image',region='accessory'),
                item('text','other','Hi suggestion',730,570,'sender_avatar','keyboard text',region='keyboard'),
                item('text','self','Hr',483,105,'sender_avatar','text',region='timeline'),
            ]),u)
            self.assertEqual(r['items'][1]['kind'],'suggestion')
            self.assertEqual(r['items'][2]['kind'],'suggestion')
            self.assertEqual(r['items'][3]['kind'],'draft')
            self.assertEqual(r['replyCandidate']['content'],'Of course')
            self.assertTrue(all(x['author']=='none' for x in r['items'][1:]))
            vague=android.conversation_observation(result([item('image','other','Picture',300,700,'sender_avatar','image')]),u)
            self.assertEqual(vague['items'][0]['author'],'unknown')
            self.assertIsNone(vague['replyCandidate'])

    def test_repeated_composer_adjacent_controls_are_not_received_stickers(self):
        for pkg,control in (('com.example.a','opaque_id'),('org.example.b','Select attachment'),('org.example.c','same-role')):
            nodes=[node('Friend',200,80),node('Hr',440,486,True,True),
                   node('Friend',72,275)]
            nodes.extend(dict(node(control,x,383),clickable=True) for x in (172,444,744,972))
            u=ui(pkg,nodes)
            rows=[item('sticker','other','Received sticker',325,190,'sender_avatar','Friend avatar',anchors=[2],speaker='Friend')]
            rows.extend(item('image','other','Picture '+str(i),x,380,'sender_avatar','Friend',speaker='Friend')
                        for i,x in enumerate((167,375,742)))
            r=android.conversation_observation(result(rows),u)
            self.assertEqual(r['items'][0]['author'],'other')
            self.assertTrue(all(x['kind']=='suggestion' and x['author']=='none' for x in r['items'][1:]))
            self.assertEqual(r['replyCandidate']['content'],'Received sticker')
            # Without a focused editor the same layout is not an accessory
            # inference; it could be a received photo album or gallery.
            nodes[1]['focused']=False
            self.assertFalse(android.composer_accessory_controls(android.conversation_controls(u)))
            self.assertTrue(all(x['kind']=='image' for x in android.conversation_observation(result(rows),u)['items'][1:]))

    def test_active_phone_memory_step_does_not_load_room_motion_context(self):
        u=ui('org.example.chat',[node('Friend',200,80),node('Message...',400,900,True,True)])
        g=dict(goal='Reply to friend',assignment=dict(goal='Reply to friend',ids=[7]),instructions=['Reply to friend'],
               phase='act',next='memory',steps=['Recall the keyboard method'],tests=['Message sent'],gap='')
        view=android.conversation_observation(result([item('text','other','Hi',220,500)]),u)
        obs=dict(purpose=g,available=dict(phone=['type','tap'],memory=[]),phoneHeld=True,
                 phoneTask=dict(request=7,status='active',mode='general',requestText='Reply to friend'),
                 android=u,externalConversation=view,ownerReadThrough=7,
                 observedMovements='M'*15000,learnedActions='L'*3000,visualReferences='V'*3000,placement='P'*3000)
        cfg=dict(model='local',slot=False,vision=True,personality='')
        with patch.object(brain,'_complete',return_value=dict(action='memory',target='',text='',intent='Recall keyboard')) as call:
            self.assertEqual(brain.choose(cfg,obs,screen=b'fake_png')['action'],'memory')
        payload=call.call_args.args[0]
        content=payload['messages'][1]['content']
        state=json.loads(content)
        self.assertEqual(state['phoneTask']['request'],7)
        self.assertEqual(state['purpose']['assignment']['goal'],'Reply to friend')
        self.assertIn('externalConversation',state)
        self.assertNotIn('observedMovements',state)
        self.assertNotIn('learnedActions',state)
        self.assertNotIn('visualReferences',state)
        self.assertNotIn('placement',state)
        self.assertLess(len(content),5000)

    def test_plan_and_actuator_receive_external_conversation_observation(self):
        u=ui('org.example.chat',[node('Chat',400,80),node('Hi',220,500),
            node('Message...',400,900,True,True)])
        view=android.conversation_observation(result([item('text','other','Hi',220,500,anchors=[1])]),u)
        g=dict(purpose.fresh(),goal='Reply to friend',assignment=dict(goal='Reply to friend',ids=[7]),
               ids=[7],instructions=['Reply to friend'],incoming=[],tests=['Reply delivered'])
        obs=dict(purpose=g,available=dict(phone=['tap','type','back'],wait=[]),phoneHeld=True,
                 phoneTask=dict(request=7,status='active',mode='general',requestText='Reply to friend'),
                 externalConversation=view,android=u,ownerReadThrough=7)
        proposed=dict(change='continue',goal='Reply to friend',steps=['Type a reply'],tests=['Reply delivered'],checks=[],result='proceed',gap='',next='phone',operation='phone/type',controlIndex=-1)
        cfg=dict(model='local',slot=False,vision=True,personality='')
        with patch.object(brain,'_complete',side_effect=[proposed,dict(approve=True,condition='Focused editor',operation='phone/type',controlIndex=-1)]) as calls:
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
