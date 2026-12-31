"""Offline notebook, source, correction and sleep replays in an isolated SQLite world."""
import json
from pathlib import Path
import tempfile
import unittest

import resident_dream as dream
import resident_experience as history
import vault
from world import World


class KnowledgeGrounding(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/'room.sqlite'
        self.world=World(self.path,10,portrait=True)
        self.addCleanup(self.world.db.close)
        self.world.autonomous_resident=True
        self.db=self.world.db
        self.book=self.world.vault
        self.meta={'sleepWindow':dict(id='night',start=100,previousEnd=10)}

    def event(self,kind,at=20,**details):
        history.put(self.db, dict(kind=kind,at=at,**details))
        return self.db.execute('SELECT max(seq) FROM resident_experience_events').fetchone()[0]

    def save(self,body,refs=(),**fields):
        with self.db:
            self.book.apply(dict(action='memory',target='save',
                                 note=dict(body=body,experienceRefs=list(refs),**fields)),40)
        return self.db.execute('SELECT max(id) FROM vault_notes').fetchone()[0]

    def test_valid_link_or_quoted_receipt_is_never_proof(self):
        attempt=self.event('decision and dispatch result',action='phone',outcome='started',
                           expectedEffect='Available offline')
        accepted=self.event('action result',action='phone',confidence='input accepted',
                            observation='Offline option tapped')
        unrelated=self.event('action result',action='sit',confidence='observed',
                             before={'posture':'standing'},after={'posture':'sitting'})
        page=dream.context(self.world,self.meta,8192)
        claim='The document is available offline.'
        with self.db:
            dream.apply(self.world,dict(action='memory',target='save',reflection='Something to check.',
                        note=dict(kind='fact',body=claim,experienceRefs=[attempt,accepted,unrelated])),
                        page,'thought',101)
        self.assertEqual(self.book.stats()['active'],1)
        row=self.world.query_context('memory:1')['record']
        self.assertEqual(row['kind'],'hypothesis')
        self.assertEqual(row['source'],'sleep review')
        self.assertEqual(row['note'],claim)
        self.assertEqual(row['sources'][1]['confidence'],'input accepted')
        self.assertEqual(list(row['historicalMeasurements']),['posture'])
        self.book.export()
        self.assertIn('kind: hypothesis',(self.book.root/'Note-000001.md').read_text())
        self.save('observed: exported to another device',kind='episode')
        forged=next(n for n in self.book.learning_evidence('exported') if n['id']==2)
        self.assertEqual(forged['confidence'],'historical note; outcome unverified')

    def test_changed_state_revision_and_old_links_do_not_reaffirm_belief(self):
        event=self.event('action result',action='switch_lamp',confidence='observed',
                         before={'lamp':False},after={'lamp':True})
        ident=self.save('lamp=true',[event],kind='fact')
        row=vault.model_note(self.book._get(ident),{'lamp':False})
        self.assertEqual(row['status'],'historical measurement')
        self.assertEqual(row['differsNow'],{'lamp':False})
        self.assertEqual(row['historicalMeasurements']['lamp']['at'],20)
        revised='lamp=true so all lights are working'
        with self.db:
            self.book.apply(dict(action='memory',target='revise',
                                 note=dict(id=ident,body=revised,experienceRefs=[event])),41)
        self.assertEqual(self.book._get(ident)['status'],'hypothesis')
        with self.db:
            self.book.apply(dict(action='memory',target='revise',
                                 note=dict(id=ident,body='lamp=true')),42)
        record=self.world.query_context('memory:'+str(ident))['record']
        self.assertEqual(record['relatedEventIds'],[event])
        self.assertEqual(record['sources'],[])
        self.assertEqual(record['status'],'hypothesis')
        self.assertEqual(self.book._get(self.save('lamp=false',[event]))['status'],'hypothesis')
        self.assertEqual(self.book._get(self.save('lamp=true',title='With link',links=[event]))['status'],'hypothesis')

    def test_sleep_recall_then_waking_retrieval_does_not_report_skill_mastery(self):
        old=self.event('action result',at=6,action='sit',confidence='observed',
                       before={'posture':'standing'},after={'posture':'sitting'})
        new=self.event('action result',at=50,action='stand',confidence='observed',
                       before={'posture':'sitting'},after={'posture':'standing'})
        late=self.event('action result',at=105,action='walk')
        first=dream.context(self.world,self.meta,4096)
        self.assertEqual([r['id'] for r in first['history']['events']],[new])
        with self.db:
            dream.apply(self.world,dict(action='memory',target='recall',
                        note={'experienceRefs':[old,late]}),first,'recall',102)
        second=dream.context(self.world,self.meta,4096)
        self.assertEqual(second['history'],first['history'])
        self.assertEqual([r['id'] for r in second['recalledEvents']],[old])
        self.assertEqual(second['recalledEvents'][0]['measured'],{'posture':'sitting'})
        with self.db:
            dream.apply(self.world,dict(action='memory',target='save',note=dict(kind='skill',
                        body='Compare posture before and after a transition.',experienceRefs=[old,new])),
                        second,'synthesis',103)
            self.world.persist()
        other=World(self.path,120,portrait=True)
        self.addCleanup(other.db.close)
        skill,=other.vault.learning_skills('posture')
        self.assertEqual(skill['experienceRefs'],[old,new])
        self.assertEqual(skill['kind'],'candidate skill')
        self.assertEqual(skill['historicalMeasurements']['posture']['value'],'standing')
        self.assertEqual(other.vault.learning_skills('painting'),[])
        # Apply the candidate rule in an isolated world and inspect the
        # independent endpoint. This exercises recall and execution plumbing,
        # without treating our choice as a model-selected or mastered skill.
        other.autonomous_resident=True
        operation=other.begin(dict(action='sit',target='',intent='Rest'),121,resident=True)
        for stamp in range(122,150):
            other.tick(stamp)
            if not other.s['activity']:break
        record=other.query_context('operation:'+operation)['record']
        result=next(e for e in record if e['kind']=='action result')
        self.assertEqual(history.observed_fields(result)['posture'],'sitting')
        self.assertEqual(other.vault.learning_skills('posture')[0]['kind'],'candidate skill')

    def test_buried_fragment_recalled_without_replaying_active_archive(self):
        first=self.save('The turquoise pigment may need a different binder.')
        with self.db:
            for index in range(100):
                self.book.apply({'remember':f'Unrelated entry {index}'},50+index)
        self.world.inbox('What do you remember about turquoise?', 'neutral-pigment',170)
        notes=self.world.observe(171)['memories']
        self.assertEqual([n['id'] for n in notes],[first])
        self.assertEqual(self.world.query_context('catalog:memory:0')['record']['totalCount'],101)
        self.assertEqual(self.world.query_context('memory:101')['record']['note'],'Unrelated entry 99')

    def test_owner_legacy_and_provisional_ideas_are_distinct(self):
        with self.db:
            self.book.owner_edit(dict(op='save',kind='fact',title='Shelf',body='The shelf is blue.'),14)
            self.db.execute("INSERT INTO vault_notes(title,body,kind,stamp) VALUES('Journal','It is raining','fact',15)")
            self.book.apply({'remember':'Tomorrow may be sunny'},16)
        owner,legacy,guess=[self.world.query_context('memory:'+str(i))['record'] for i in range(1,4)]
        self.assertEqual((owner['source'],owner['kind']),('owner','report'))
        self.assertEqual((legacy['source'],legacy['status']),('legacy','unverified'))
        self.assertEqual(guess['kind'],'hypothesis')

    def test_relevance_and_graph_work_without_fts_or_a_record_quota(self):
        related=self.save('Avoid over-tightening the adjustable joint')
        self.save('Use the tripod for landscapes',links=[related])
        for index in range(30):
            self.save('landscape alternates '+str(index))
        for fts in (True,False) if self.book.fts else (False,):
            self.book.fts=fts
            self.assertIn(related,{n['id'] for n in self.book.relevant('tripod')})
            brief=self.book.relevant('landscape',512)
            wide=self.book.relevant('landscape',8192)
            self.assertGreater(len(wide),len(brief))
            self.assertGreater(len(wide),16)

    def test_delivery_receipt_stays_scoped_to_private_channel(self):
        receipt=self.world.resident_correspondence(dict(action='text',text='Private fixture'),
                self.world.observe(15),16,operation='private-operation')
        event=json.loads(self.db.execute("SELECT body FROM resident_experience_events WHERE "
            "json_extract(body,'$.operation')='private-operation'").fetchone()[0])
        self.assertEqual(history.observed_fields(event),{'room.deliveredMessageId':receipt['messageId']})
        self.assertFalse(history.observed_fields(dict(event,operation='wrong-operation')))
        self.assertFalse(history.observed_fields(dict(event,kind='decision and dispatch result')))

    def test_oversized_review_and_revision_bound_lookup(self):
        import brain
        import resident_prompt
        body='kiln temperature 🏺 ' * 1800
        with self.db:
            ident=self.book.episode('Ceramics',body,12)
            measured=self.book.experience('inspect','No reading available','observed failure',15)
        self.world.inbox('What happened with the kiln?', 'ceramics-1',16)
        observation=self.world.observe(17)
        observation.update(thinkingDepth='deep',thoughtLane=4)
        brain.resident_learning_context(self.world,observation,'kiln','deep')
        review=observation['experienceReview']['episodes']
        self.assertIn(measured,{n['id'] for n in review})
        note=next(n for n in review if n['id']==ident)
        ref=note['contextLookupId']
        self.assertEqual(ref,'memory:'+str(ident))
        prompt=resident_prompt.project(brain.resident_context(observation),16128)
        self.assertNotIn(body,str(prompt))
        self.assertIn(ref,str(prompt))
        pieces=[]
        while ref:
            page=self.world.query_context(ref,page_budget=2200)
            pieces.append(page['record']['jsonFragment'])
            ref=page['next']
        self.assertGreater(len(pieces),2)
        original=json.loads(''.join(pieces))
        self.assertEqual(original,self.world.query_context('memory:'+str(ident))['record'])
        self.assertEqual(original['note'],body)
        saved=page['reference']
        with self.db:
            self.book.apply(dict(action='memory',target='revise',
                note=dict(id=ident,body='A corrected interpretation.')),30)
        with self.assertRaises(ValueError):
            self.world.query_context(saved,page_budget=2200)

    def test_review_scales_with_space_and_retains_contrary_evidence(self):
        with self.db:
            failed=self.book.experience('measure','Meter unavailable','observed failure',11)
            for i in range(45):
                self.book.experience('monitor','Display '+str(i),'observed',12+i)
        small=self.book.learning_evidence('display',byte_budget=2400)
        large=self.book.learning_evidence('display',byte_budget=9000)
        self.assertIn(failed,{n['id'] for n in small})
        self.assertGreater(len(large),len(small))
        self.assertGreater(len(large),10)

    def test_current_correspondence_cues_candidate_skill_once(self):
        import brain
        import resident_prompt
        ident=self.save('Use a stencil over linen',kind='skill')
        self.world.inbox('How did you mark the linen?', 'textile-1',50)
        observation=self.world.observe(51)
        observation.update(thinkingDepth='reflect')
        brain.resident_learning_context(self.world,observation,'pigment','reflect')
        prompt=resident_prompt.project(brain.resident_context(observation),16128)
        self.assertIn(ident,{n['id'] for n in prompt['learnedSkills']})
        self.assertNotIn(ident,{n['id'] for n in prompt['memories']})
