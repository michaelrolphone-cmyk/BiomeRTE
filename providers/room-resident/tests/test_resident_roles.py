import copy,json,unittest
import brain
import resident_context_data as data

class NativeRoomRoles(unittest.TestCase):
    def test_native_turns_are_chronological_verbatim_and_not_duplicated(self):
        one=data.room_message({'id':1,'from':'resident','text':'I asked about the vase.','time':1})
        two=data.room_message({'id':2,'from':'owner','text':'I prefer blue.\nWhat do you think?','time':2})
        three=data.room_message({'id':3,'from':'coach','text':'Consider the light.','time':3})
        unknown=data.room_message({'id':4,'from':'unknown','text':'Unattributed text.'})
        context={'conversation':[one,unknown], 'incomingMessages':[three,two], 'ownerInputHistory':[two], 'externalConversation':{'latestTurn':{'content':'Different app'}}}
        original=copy.deepcopy(context)
        body,returned=brain.resident_wire({},'Owner-editable system prompt',context,[])
        self.assertEqual(context,original)
        self.assertEqual([m['role'] for m in body['messages']],['system','user','user','user'])
        self.assertEqual(body['messages'][-1]['content'].split('\n',1)[1],three['text'])
        turns=body['messages'][1:-2]+body['messages'][-1:]
        self.assertEqual([m['content'].split('\n',1)[1] for m in turns],[two['text'],three['text']])
        observed=json.loads(data.observation_content(body['messages']))
        self.assertEqual(observed['conversation'][0]['from'],'resident')
        self.assertNotIn('text',observed['conversation'][0])
        self.assertEqual(observed['conversation'][1]['text'],'Unattributed text.')
        self.assertEqual(observed['externalConversation'],context['externalConversation'])
        self.assertEqual(returned['conversation'],context['conversation'])
        self.assertEqual(observed['reportedRoomSpeech'][0]['quotedPastSpeech'],one['text'])
        self.assertEqual(sum(str(m['content']).count(one['text']) for m in body['messages']),1)
        for message in (two,three):
            self.assertNotIn(message['text'],body['messages'][-2]['content'])
        self.assertEqual(body['messages'][0]['content'],'Owner-editable system prompt')

    def test_no_room_history_keeps_normal_payload(self):
        body,_=brain.resident_wire({},'System',{'available':{'wait':[]}},[])
        self.assertEqual([m['role'] for m in body['messages']],['system','user'])
        self.assertEqual(json.loads(body['messages'][-1]['content'])['available'],{'wait':[]})
