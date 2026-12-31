"""Real native goal replacement, review presentation, and Room-text custody."""
from copy import deepcopy
import hashlib,io,json,time,unittest
from xml.etree import ElementTree as ET
from unittest.mock import patch
from PIL import Image
import brain
import phone_control as pc
import resident_context_data as context_data
import resident_grounding as grounding
import resident_nova as nova
import resident_prompt as prompt
import resident_wire_compact as compact
import test_resident_nova as fixtures
import test_sensenova_android as android_fixtures

class ReviewReceipts(unittest.TestCase):
    def setUp(self):
        f=self.f=fixtures.GoalLoop("test_uninterrupted_steps_periodic_review_and_chart_feedback")
        f.setUp();self.addCleanup(f.doCleanups);self.w=f.w
    def goal(self):return self.w.s['residentMind']['novaGoal']
    def notice(self,n):
        g=self.goal()
        with self.w.lock,self.w.db:
            for j in range(n):
                nova._notice(self.w,g,dict(goalId=g['id'],goalRevision=g['revision'],thoughtId=g['thoughtId']),
                    'Observed no selection '+str(j),time.time(),outcome='no-action-selected')
    def test_explicit_replace_same_text_starts_a_distinct_goal_and_keeps_prior(self):
        self.f.edit(goal="Inspect the shelf",reviewEvery=1)
        self.notice(1)
        self.f.edit(state="ended")
        old=deepcopy(self.goal());old_id=old['id']
        self.assertEqual(self.f.edit(goal=old["goal"],change="replace"),"Physical goal active")
        new=self.goal()
        self.assertNotEqual(new['id'],old_id)
        self.assertEqual(new['revision'],old['revision']+1)
        self.assertEqual(new['state'],'active')
        self.assertEqual(new['outcomes'],0)
        self.assertEqual(new['priorWork']['id'],old_id)
        self.assertEqual(new['priorWork']['latest']['status'],'no-action-selected')
        self.assertTrue(self.w.query_context('goal:'+old_id+':0')['record']['events'])
        identity=new['id'];self.f.edit(state='paused')
        self.f.edit(goal=old['goal'],change='revise',state='active')
        self.assertEqual(self.goal()['id'],identity)
    def test_exact_projected_ordinals_do_not_ack_omitted_details(self):
        self.f.edit(goal="Inspect the shelf",reviewEvery=1)
        self.notice(12)
        observed=self.f.view()
        self.assertEqual([r['ordinal'] for r in observed['review']['results']],list(range(5,13)))
        self.assertEqual(observed['review']['earlierInHistory'],4)
        original={'novaGoal':observed,'thinkingDepth':'critical','available':{'think':[]}}
        projected=prompt.project(original,600)
        body,_=brain.resident_wire({},'Editable system',projected,[])
        receipt=prompt.wire_review_receipt(body)
        self.assertEqual(receipt['through'],12)
        self.assertLess(len(receipt['presentedOrdinals']),8)
        self.assertEqual(receipt['presentedOrdinals'][-1],12)
        with self.w.lock,self.w.db:
            nova.apply(self.w,None,{'novaGoal':observed,'transportNovaReview':receipt},'review-1',time.time())
            self.w.persist()
        g=self.goal();self.assertEqual(g['aggregateReportedThrough'],12)
        self.assertEqual(g['reportedThrough'],0)
        coverage=nova.review_coverage(g)
        self.assertEqual(coverage['detailPresentedCount'],len(receipt['presentedOrdinals']))
        self.assertEqual(coverage['unpresentedDetailCount'],12-len(receipt['presentedOrdinals']))
        self.assertNotIn('review',self.f.view()) # no mandatory re-review loop
        ref=coverage['historyLookup'];events=[]
        while ref:
            page=self.w.query_context(ref,page_budget=350)['record']
            events.extend(page['events']);ref=page['next']
        ordinals=[r['ordinal'] for r in events if r.get('kind')=='physical selection']
        self.assertEqual(ordinals,list(range(1,13)))
        self.assertTrue(all(self.w.query_context(e['reference'])['record'] for e in events))
        old_id=g['id'];self.notice(1)
        latest=self.f.view()
        self.assertEqual(latest['review']['newOutcomes'],1)
        self.assertEqual(latest['review']['results'][-1]['ordinal'],13)
        self.assertEqual(latest['id'],old_id)
    def test_legacy_aggregate_watermark_not_retroactive_detail_claim(self):
        self.f.edit(goal="Observe the lamp")
        self.notice(4);g=self.goal()
        for k in ('aggregateReportedThrough','presentedOutcomeRanges','legacyAggregateThrough'):g.pop(k)
        g['reportedThrough']=4
        v=self.f.view()
        self.assertEqual(v['reviewCoverage']['legacyAggregateThroughWithoutDetailReceipt'],4)
        self.assertEqual(v['reviewCoverage']['detailPresentedCount'],0)
        self.assertNotIn('review',v)
        nova.apply(self.w,None,{'novaGoal':v},'upgrade',time.time())
        self.assertEqual(g['reportedThrough'],0)
        self.assertEqual(g['aggregateReportedThrough'],4)
        self.assertEqual(g['goal'],'Observe the lamp')

class RoomScreenText(unittest.TestCase):
    def test_native_fingerprint_validation_and_exact_source_identity_without_raw_text(self):
        import sys
        from pathlib import Path
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'android'))
        import handset
        speech='I saw an imaginary advertisement.'
        xml=ET.fromstring('<hierarchy><node package="org.biomerte.room" text="'+speech+'" visible-to-user="true" class="android.widget.TextView" bounds="[10,20][110,120]"/><node package="org.biomerte.room" text="Secret draft" visible-to-user="true" editable="true" class="android.widget.EditText" bounds="[10,120][110,220]"/><node package="org.other.app" text="'+speech+'" visible-to-user="true" bounds="[10,120][110,220]"/><node package="org.biomerte.room" text="'+speech+'" visible-to-user="false" bounds="[10,120][110,220]"/></hierarchy>')
        fingerprints=handset.room_text_fingerprints(xml,200,400)
        self.assertEqual(fingerprints,[{'sha256':hashlib.sha256(speech.encode()).hexdigest(),'bounds':[50,50,550,300]}])
        from live_capture import Frame
        component=pc.ROOM+'/.MainActivity'
        xml.attrib.update({'resumed-component':component,'focused-package':pc.ROOM,'focused-window':'1','window-type':'1','focus-kind':'resumed-activity','rotation':'0'})
        jpeg=io.BytesIO();Image.new('RGB',(200,400),'gray').save(jpeg,'JPEG')
        frame=Frame((component,200,400,ET.tostring(xml),jpeg.getvalue()));frame.state='current'
        def no_adb(*a,**k):self.fail('paired evidence must not trigger additional device query')
        native=handset.observation(no_adb,component,None,capture=frame)
        self.assertEqual(native['nodes'],[])
        self.assertEqual(native['roomVisibleTextFingerprints'],fingerprints)
        # The hash changes if a measured displayed message changes.
        changed=Frame((component,200,400,frame[3].replace(speech.encode(),b'Another statement'),frame[4]));changed.state='current'
        self.assertNotEqual(handset.observation(no_adb,component,None,capture=changed)['view'],native['view'])
        xml.attrib['protected']='credential-field'
        private=Frame((component,200,400,ET.tostring(xml),frame[4]));private.state='current'
        self.assertNotIn('roomVisibleTextFingerprints',handset.observation(no_adb,component,None,capture=private))
        ui=pc.observation(dict(native,device='play',apps=[pc.ROOM],catalog=[]))
        # Actual native Nova payload retains pixels and source meaning, not
        # private Room message IDs or raw text hashes.
        import sensenova_android as android_nova
        snap=dict(ui=ui,frame=jpeg.getvalue(),meta={'screenSize':[200,400]},residentGoal=True)
        remote=android_nova.payload(snap,'Find a reference','choice')
        self.assertEqual(remote['state']['android']['displaySource'],'local Room correspondence')
        self.assertEqual(remote['state']['android']['observedNonEditableTextRegions'],[[50,50,550,300]])
        self.assertNotIn('sha256',json.dumps(remote['state']))
        self.assertNotIn(speech,json.dumps(remote['state']))
        self.assertEqual(ui['nodes'],[])
        self.assertEqual(ui['roomVisibleTextFingerprints'],fingerprints)
        one=context_data.room_message({'id':1,'from':'resident','text':speech,'time':1})
        two=context_data.room_message({'id':2,'from':'owner','text':speech,'time':2})
        obs={'android':ui,'conversation':[one,two],'available':{'think':[]}}
        content=[{'type':'image_url','image_url':{'url':'data:image/jpeg;base64,EXACT_PIXELS'}}]
        body,_=brain.resident_wire({},'Editable system',obs,content)
        parts=context_data.observation_content(body['messages'])
        actual=compact.expand(json.loads(parts[0]['text']))
        self.assertEqual(parts[1],content[0])
        self.assertNotIn('roomVisibleTextFingerprints',actual['android'])
        match=actual['roomScreenEvidence']['matches'][0]
        self.assertEqual(match['bounds'],[50,50,550,300])
        self.assertEqual(match['matchingRoomMessages'],[{'messageId':1,'author':'resident','contextLookupId':'message:1'},{'messageId':2,'author':'owner','contextLookupId':'message:2'}])
        self.assertIn('not observations',actual['roomScreenEvidence']['meaning'])
        self.assertEqual(actual['decisionEvidence']['android']['package'],pc.ROOM)
        protected=deepcopy(obs);protected['android']['sensitive']=True
        packet,_=brain.resident_wire({},'Editable system',protected,[])
        val=compact.expand(json.loads(context_data.observation_content(packet['messages'])))
        self.assertNotIn('roomScreenEvidence',val)
        self.assertNotIn('roomVisibleTextFingerprints',val['android'])
