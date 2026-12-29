"""Current measured correspondence source survives optional text budgeting."""
import hashlib,json,unittest
import brain
import phone_control as pc
import resident_context_data as ctx
import resident_grounding as grounding
import resident_wire_compact as compact
import test_sensenova_android as fixtures

class PrebudgetSource(unittest.TestCase):
    def test_exact_current_source_is_indexed_before_message_pruning(self):
        f=fixtures.AndroidManual();f.setUp();self.addCleanup(f.doCleanups)
        texts=["First displayed Room message","Another old displayed message","Latest displayed message"]
        for i,text in enumerate(texts):f.world.inbox(text,"neutral-room-source-"+str(i),11+i)
        fingerprints=[dict(sha256=hashlib.sha256(text.encode()).hexdigest(),bounds=[10,i*100+20,900,i*100+90]) for i,text in enumerate(texts)]
        packet=dict(f.ui,package=pc.ROOM,apps=[pc.ROOM],view='d'*64,catalog=[],nodes=[],captureState='current',
                    focusWindow=dict(kind='resumed-activity',package=pc.ROOM,resumedPackage=pc.ROOM,windowId=1,windowType=1,protection=''),
                    capturedAt=15,frameSequence=5,roomVisibleTextFingerprints=fingerprints)
        f.pair(packet,15)
        obs=f.world.observe(15);obs['thinkingDepth']='critical'
        brain.resident_learning_context(f.world,obs,'The room','critical')
        index=obs['roomScreenEvidence'];self.assertEqual(len(index['matches']),3)
        self.assertEqual(index['frameSequence'],5)
        # Simulate optional context transport preserving only latest message,
        # with source metadata bound before pruning. Do not copy old prose.
        for key in ('incomingMessages','conversation','inputEvents','ownerInputHistory','roomTurnMessages'):
            if key in obs:obs[key]=[x for x in obs[key] if x.get('text')==texts[-1]]
        body,_=brain.resident_wire({},'Editable system',brain.resident_context(obs),[])
        sent=compact.expand(json.loads(ctx.observation_content(body['messages'])))
        matches=sent['roomScreenEvidence']['matches']
        self.assertEqual(len(matches),3)
        self.assertEqual([m['bounds'] for m in matches],[x['bounds'] for x in fingerprints])
        self.assertFalse(any(texts[0] in str(m['content']) for m in body['messages']))
        self.assertNotIn('roomVisibleTextFingerprints',sent['android'])
        # A changed or protected observation cannot reuse the precomputed matches.
        obs['android']['frameSequence']=6
        body,_=brain.resident_wire({},'Editable system',brain.resident_context(obs),[])
        changed=compact.expand(json.loads(ctx.observation_content(body['messages'])))
        self.assertLess(len(changed['roomScreenEvidence']['matches']),3)
        obs['android']['sensitive']=True
        body,_=brain.resident_wire({},'Editable system',brain.resident_context(obs),[])
        protected=compact.expand(json.loads(ctx.observation_content(body['messages'])))
        self.assertNotIn('roomScreenEvidence',protected)
