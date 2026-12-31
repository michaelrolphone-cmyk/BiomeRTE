"""Verify evidence binding at the actual waking serialization boundary."""
from copy import deepcopy
import hashlib
import json
import unittest

import brain
import phone_control
import resident_context_data as cd
import resident_prompt
from resident_wire_compact import expand


def turn(mid, sender, text):
    return cd.room_message({'id':mid, 'from':sender, 'text':text})


def read(source):
    original = deepcopy(source)
    body, _ = brain.resident_wire({}, 'editable', source, [])
    assert original == source
    return expand(json.loads(cd.observation_content(body['messages'])))


class DecisionState(unittest.TestCase):
    def setUp(self):
        self.claim = 'It is already done.'
        self.message = turn(3, 'resident', self.claim)
        self.ui = dict(package=phone_control.ROOM, capturedAt=10, frameSequence=16,
            nodes=[dict(label=self.claim, bounds=[1,2,90,30], clickable=False)],
            roomVisibleTextFingerprints=[dict(bounds=[1,2,90,30],
                sha256=hashlib.sha256(self.claim.encode()).hexdigest())])
        self.ctx = dict(android=self.ui, conversation=[self.message],
                        incomingMessages=[turn(4,'owner','What did you mean?')])

    def test_one_source_with_exact_antecedent_and_visible_copy(self):
        d = read(self.ctx)
        self.assertEqual(d['reportedRoomSpeech'][0]['quotedPastSpeech'], self.claim)
        self.assertEqual(d['android']['nodes'][0]['displayedSelfSpeech'], ['message:3'])
        self.assertEqual(json.dumps(d).count(self.claim), 1)
        self.assertEqual(d['decisionEvidence']['android']['knownInteractiveNodeIndices'], [])
        self.assertEqual(d['android']['nodes'][0]['bounds'], [1,2,90,30])

    def test_never_collapse_an_ambiguous_match_or_a_real_control(self):
        for edit in ({'clickable':True}, {'editable':True}, {'bounds':[1,2,90,31]}):
            ui = dict(self.ui, nodes=[dict(self.ui['nodes'][0], **edit)])
            self.assertEqual(read(dict(self.ctx,android=ui))['android']['nodes'], ui['nodes'])
        self.ctx['conversation'].append(turn(2,'owner',self.claim))
        self.assertEqual(read(self.ctx)['android']['nodes'], self.ui['nodes'])

    def test_identity_mentions_are_ambiguous_and_cannot_come_from_self(self):
        names = ['example.one','example.two']
        self.ui.update(apps=names, appIdentities=[dict(label='Gallery', package=p,
                        source=phone_control.APP_IDENTITY_SOURCE) for p in names])
        self.ctx['conversation'] = [turn(3,'resident','Gallery is open')]
        self.assertNotIn('goalComparison', read(self.ctx)['decisionEvidence']['android'])
        self.ctx['incomingMessages'] = [turn(4,'owner','Look at Gallery')]
        phone = read(self.ctx)['decisionEvidence']['android']
        comp = phone['goalComparison']
        self.assertNotIn('destinationFromInstruction', comp)
        self.assertEqual(comp['focusComparison'], dict.fromkeys(names, 'not focused'))
        self.assertEqual(len(comp['installedNamesByMessage']['4']),2)
        self.ui['stale'] = True
        self.assertNotIn('goalComparison', read(self.ctx)['decisionEvidence']['android'])

    def test_covered_destination_and_available_methods_are_not_success(self):
        self.ui['focusWindow'] = dict(package='window', resumedPackage='destination')
        self.ctx.update(novaGoal=dict(id='g',revision=2,targetPackage='destination',state='yielded'),
                        sensorimotorRouting=dict(mode='sensenova',delegatedAffordances=dict(
                            androidActions=['back','tap'])))
        comp = read(self.ctx)['decisionEvidence']['android']['goalComparison']
        self.assertEqual(comp['focusComparison'],{'destination':'resumed behind focused window'})
        self.assertEqual(comp['availableToSenseNova'],['back'])
        self.assertNotIn('availableDirectly',comp)

    def test_yield_does_not_promote_an_older_operation_across_revisions(self):
        old = dict(operation='x', goalId='g',goalRevision=1,executed=True,action='phone',
                   deviceEvidence=dict(observedAt=6,before={'package':'x'},after={'package':'x'},changed=[]))
        claim = dict(goalId='g',goalRevision=2,executed=False,observationSource='model selection report',
                     observation='Done',status='goal-reported-complete')
        self.ctx['novaGoal'] = dict(id='g',revision=2,state='yielded',lastOperation=old,
                                    review=dict(results=[old,claim]))
        d = read(self.ctx)
        summary = d['decisionEvidence']['delegation']
        self.assertIn('reportOnly',summary)
        self.assertNotIn('delivery',summary)
        self.assertEqual(summary['operationScope'],'earlier revision')
        self.assertEqual(summary['lastOperation']['goalRevision'],1)
        self.assertEqual(d['novaGoal']['review']['results'][0]['operation'],'x')
        old['goalRevision']=2
        self.assertIn('No change measured',read(self.ctx)['decisionEvidence']['delegation']['delivery'])
        old['executed']=None
        self.assertIn('Unknown',read(self.ctx)['decisionEvidence']['delegation']['delivery'])

    def test_original_user_purpose_survives_budget_pressure_and_later_conversation(self):
        original = turn(1,'owner','Inspect the archive')
        self.ctx['conversation'].insert(0,original)
        self.ctx['workingPlan'] = dict(sourceMessageIds=[1], intentionId='i')
        resident_prompt.correspondence(self.ctx,0,set())
        self.assertIn(original,self.ctx['conversation'])

    def test_legacy_note_and_explanation_do_not_reappear_as_measurements(self):
        row = dict(id=7,kind='retained episode',noteId=5,observation=self.claim)
        self.ctx.update(conversation=[],android={},activityContinuity=dict(recent=[row]),
                        novaGoal=dict(id='g',goal='Do something',reason=self.claim))
        d=read(self.ctx)
        self.assertNotIn(self.claim,str(d))
        self.assertEqual(d['activityContinuity']['recent'][0]['contextLookupId'],'memory:5')
        self.assertEqual(d['detailLookup']['novaGoal'],'detail:novaGoal:0')

    def test_native_room_fingerprints_deduplicate_only_implicit_attached_quotes(self):
        ui = phone_control.observation(dict(self.ui,view='b'*64,captureState='current',device='play',
            focusWindow=dict(package=phone_control.ROOM,kind='resumed-activity',
                             resumedPackage=phone_control.ROOM,windowId=2)))
        self.assertEqual(ui['nodes'], [])
        self.ctx.update(android=ui,androidImageEvidence=dict(attached=True))
        quote = read(self.ctx)['reportedRoomSpeech'][0]
        self.assertEqual(quote['displayedAt'],[1,2,90,30])
        self.assertEqual(quote['contextLookupId'],'message:3')
        self.assertNotIn('quotedPastSpeech',quote)
        for variation in ('reply','ambiguous','unattached'):
            c=deepcopy(self.ctx)
            if variation == 'ambiguous':
                c['conversation'].append(turn(2,'owner',self.claim))
            if variation == 'reply':
                c['incomingMessages'][0]['replyToMessageIds']=[3]
            if variation == 'unattached':
                c['androidImageEvidence']['attached']=False
            self.assertEqual(read(c)['reportedRoomSpeech'][0]['quotedPastSpeech'], self.claim)

    def test_legacy_and_inflight_records_do_not_prove_current_delivery(self):
        self.ctx['novaGoal']=dict(id='g',revision=2,state='active',
            pendingOperation=dict(operation='started',goalId='g',goalRevision=1),
            latest=dict(operation='earlier',goalId='g',action='phone',executed=True))
        d=read(self.ctx)['decisionEvidence']['delegation']
        self.assertEqual(d['pending'][0]['operationScope'],'different goal or revision')
        self.assertEqual(d['operationScope'],'revision unknown')
        self.assertNotIn('delivery',d)

    def test_pending_effect_requires_measured_before_and_after(self):
        measured=dict(status='input accepted; effect pending',observedAt=5,
                      before={'package':'a'},after={'package':'a'})
        self.ctx['novaGoal']=dict(id='g',revision=2,state='yielded',latest=dict(
            operation='started',goalId='g',goalRevision=2,action='phone',executed=True,deviceEvidence=measured))
        delivery=lambda:read(self.ctx)['decisionEvidence']['delegation']['delivery']
        self.assertIn('No change measured',delivery())
        measured.update(before=None,changed=[])
        self.assertIn('lacks a comparable',delivery())

    def test_trimming_inventory_retains_identity_membership(self):
        packages=['local.application.opaque%03d'%i for i in range(112)]
        self.ui.update(apps=packages,appIdentities=[dict(package=p,label='Archive' if p==packages[-1] else 'Other',
                       source=phone_control.APP_IDENTITY_SOURCE) for p in packages])
        self.ctx['incomingMessages']=[turn(9,'owner','Open Archive')]
        self.ctx['novaGoal']=dict(id='g',goal='Open Archive')
        page=resident_prompt.project(self.ctx,10000)
        self.assertLess(len(page['android']['apps']),len(packages))
        self.assertIn(packages[-1],page['android']['apps'])
        comp=read(page)['decisionEvidence']['android']['goalComparison']
        self.assertEqual(comp['focusComparison'],{packages[-1]:'not focused'})

    def test_unquoted_matched_display_does_not_backfill_the_requested_app(self):
        # Preserve the observed incident's important structure without copying
        # private exchanges. Only the system and observation roles are present.
        import sqlite3
        import resident_grounding
        db=sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.execute('CREATE TABLE messages(id,sender,body)')
        rows=[(1,'owner','Inspect the Atlas collection'),(2,'resident','Collection is open'),
              (3,'resident','Already filed the card')]
        db.executemany('INSERT INTO messages VALUES(?,?,?)',rows)
        stamps=[dict(bounds=[5,i*100,800,i*100+60],sha256=hashlib.sha256(t.encode()).hexdigest())
                for i,_,t in rows]
        name='sample.destination'
        ui=phone_control.observation(dict(self.ui,view='e'*64,device='play',captureState='current',
            roomVisibleTextFingerprints=stamps,apps=[name],appIdentities=[dict(
                package=name,label='Atlas',source=phone_control.APP_IDENTITY_SOURCE)],
            focusWindow=dict(package=phone_control.ROOM,kind='resumed-activity',
                             resumedPackage=phone_control.ROOM,windowId=4)))
        ctx=dict(android=ui,roomScreenEvidence=resident_grounding.room_screen_evidence(db,ui),
                 novaGoal=dict(id='x',state='yielded',revision=1,goal=rows[0][2]),
                 sensorimotorRouting=dict(mode='sensenova',delegatedAffordances=dict(androidActions=['open'])))
        body,_=brain.resident_wire({}, 'editable', ctx, [])
        self.assertEqual([m['role'] for m in body['messages']],['system','user'])
        wire=expand(json.loads(cd.observation_content(body['messages'])))
        self.assertNotIn('reportedRoomSpeech',wire)
        self.assertEqual(len(wire['roomScreenEvidence']['matches']),3)
        phone=wire['decisionEvidence']['android']
        self.assertEqual(phone['knownInteractiveNodeIndices'],[])
        self.assertEqual(phone['goalComparison']['focusComparison'],{name:'not focused'})
        self.assertEqual(phone['goalComparison']['availableToSenseNova'],['open'])
        self.assertNotIn('delivery',wire['decisionEvidence']['delegation'])

    def test_direct_image_keeps_relevant_receipt_by_the_measured_view(self):
        from resident_grounding import labelled_parts
        self.ctx.update(android=dict(package='com.example.archive',capturedAt=55),
            available={'phone':['tap','back']},sensorimotorRouting={'mode':'direct'},
            novaGoal=dict(id='i',revision=3,state='yielded',goal='Save the file',
                lastOperation=dict(goalId='i',goalRevision=3,operation='write',action='phone',target='tap',
                    observation='Insufficient storage',executed=True,goalOutcome='unverified')))
        def label(c):
            return labelled_parts([dict(type='text',text='Android screen')],read(c))[0]['text']
        displayed=label(self.ctx)
        evidence=json.loads(displayed.strip().split('\n')[-1])
        self.assertEqual(evidence['lastPhoneReceipt']['observation'],'Insufficient storage')
        self.assertEqual(evidence['directInput']['targets'],['tap','back'])
        self.assertNotIn(self.claim,displayed)
        self.ctx['novaGoal']['revision']=4
        self.assertNotIn('Insufficient storage',label(self.ctx))
        self.ctx['android']['stale']=True
        self.assertNotIn('directInput',label(self.ctx))

    def test_prerequisite_at_image_is_conditional_and_does_not_issue_a_goal(self):
        from resident_decision_state import display_context
        self.ctx.update(novaGoal=dict(id='g',revision=1,targetPackage='archive.reader',
                        goal='Study a reference',state='yielded'),
                        sensorimotorRouting=dict(mode='sensenova'))
        data=read(self.ctx)
        before=deepcopy(data)
        proposal=display_context(data)
        self.assertEqual(proposal['possiblePrerequisites'][0]['ifDestination'],'archive.reader')
        self.assertEqual(data,before)
        self.assertNotIn('directInput',proposal)
        self.assertNotIn('objective',data['novaGoal'])
        self.ctx['android']=dict(package='archive.reader',capturedAt=55)
        self.assertFalse(display_context(read(self.ctx)))

    def test_screen_values_are_not_tap_arguments(self):
        from resident_decision_state import display_context
        nodes = [dict(label='Desk 9', x=701, y=19, clickable=False),
                 dict(label='Vacant', x=235, y=110, clickable=False),
                 dict(label='Go', x=750, y=600, clickable=True),
                 dict(label='Go', x=250, y=600, clickable=True),
                 dict(label='Input', editable=True, clickable=True, x=50, y=600),
                 dict(label='Missing location', clickable=True),
                 dict(label=self.claim, x=32, y=15, clickable=False)]
        self.ctx.update(android=dict(package='org.example.map',capturedAt=55,nodes=nodes),
            available=dict(phone=['tap']),sensorimotorRouting=dict(mode='direct'),
            novaGoal=dict(id='g',revision=1,state='active',goal='Find a desk'))
        data = read(self.ctx)
        before = deepcopy(data)
        view = display_context(data)['screenReading']
        self.assertEqual(data, before)
        self.assertEqual(view['displayedText'], ['Desk 9', 'Vacant'])
        self.assertNotIn(self.claim, str(view))
        options = view['labelledControls']
        self.assertEqual([c['node'] for c in options], [2,3,5])
        self.assertEqual([c['possibleOperation']['input'] for c in options[:2]],
                         [dict(x=750,y=600),dict(x=250,y=600)])
        self.assertNotIn('possibleOperation', options[-1])
        self.ctx['available']['phone'] = ['back']
        self.assertNotIn('possibleOperation', str(display_context(read(self.ctx))))
        self.ctx['available']['phone'] = ['tap']
        self.ctx['android']['nodesTotal'] = 130
        partial = display_context(read(self.ctx))['screenReading']
        self.assertIn('Partial', partial['source'])
        self.assertNotIn('labelledControls',partial)

    def test_control_arguments_are_local_to_direct_access_and_this_screen(self):
        from resident_decision_state import display_context
        self.ctx.update(android=dict(package='org.example.map',capturedAt=55,
            nodes=[dict(label='Browse',x=370,y=630,clickable=True)]),
            available=dict(phone=['tap']), sensorimotorRouting=dict(mode='sensenova'),
            novaGoal=dict(id='g',revision=1,state='yielded',goal='Read a report',targetPackage='org.example.library'))
        view = display_context(read(self.ctx))['screenReading']
        self.assertEqual(view['labelledControls'], [dict(node=0,label='Browse')])
        for extra in (dict(stale=True), dict(sensitive=True), dict(package=phone_control.ROOM)):
            ctx = dict(self.ctx, android=dict(self.ctx['android'],**extra))
            self.assertNotIn('screenReading', display_context(read(ctx)))
