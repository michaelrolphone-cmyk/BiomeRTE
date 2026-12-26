import copy, pathlib, tempfile, unittest
from world import World
import brain
import resident_working_memory as wm

class ResidentLearning(unittest.TestCase):
    def test_shared_state_merge_does_not_overwrite_unseen_newer_fields(self):
        mind=dict(goals=['Initial goal'],attentions=['Initial attention'],
                  thoughtSuggestions=[dict(topic='Initial',depth='deep')])
        older={'residentMind':copy.deepcopy(mind)}
        newer={'residentMind':copy.deepcopy(mind)}
        new=dict(goals=['New'],attentions=['New matter'],
                 thoughtSuggestions=[dict(topic='New matter',depth='reflect')])
        wm.merge_shared(mind,new,newer,'new',2)
        delayed=dict(goals=['Old'],attentions=['Old matter'],
                     thoughtSuggestions=[dict(topic='Old matter',depth='deep')])
        wm.merge_shared(mind,delayed,older,'late',3)
        for k,v in new.items():self.assertEqual(mind[k],v)
        self.assertEqual([r['value'] for r in mind['sharedStateHistory'] if r.get('thoughtId')=='late'],list(delayed.values()))
        self.assertEqual(brain.resident_attention_plan(copy.deepcopy(mind['thoughtSuggestions']),{}, {},4)[1][1],'New matter')
        fresh={'residentMind':copy.deepcopy(mind)}
        wm.merge_shared(mind,delayed,fresh,'fresh',4)
        self.assertEqual(mind['goals'],['Old'])
        self.assertEqual(brain.resident_attention_plan(copy.deepcopy(mind['thoughtSuggestions']),{}, {},4)[1][1],'Old matter')

    def test_nonconflicting_updates_and_aba(self):
        mind=dict(goals=['A'],attentions=['B'])
        old={'residentMind':copy.deepcopy(mind)}
        wm.merge_shared(mind,{'goals':['C']},old,'new',1)
        wm.merge_shared(mind,{'goals':['A']},{'residentMind':copy.deepcopy(mind)},'restore',2)
        wm.merge_shared(mind,{'goals':['D'],'attentions':['E']},old,'late',3)
        self.assertEqual(mind['goals'],['A'])
        self.assertEqual(mind['attentions'],['E'])

    def test_deep_observation_pairs_receipts_and_durable_skill_recall(self):
        with tempfile.TemporaryDirectory() as tmp:
            db=pathlib.Path(tmp)/'room.sqlite'
            w=World(db,10,portrait=True,silk=True)
            with w.db:
                failure=w.vault.experience('pose','Target not reachable','observed failure',11)
                accepted=w.vault.experience('input','Switch command accepted','input accepted',12)
                success=w.vault.experience('switch_lamp','Lamp changed from off to on','observed',13)
                w.s['residentMind']=dict(observations=[
                    dict(kind='action result',operation='a',action='input',observation='command accepted',confidence='input accepted'),
                    dict(kind='device result',operation='a',observation='No effect verified',confidence='unknown'),
                    dict(kind='action result',operation='b',action='switch_lamp',observation='Lamp on',confidence='observed'),
                    dict(kind='action attempt',thoughtId='c',action='pose',observation='Target not reachable',confidence='observed failure')])
                review=w.vault.learning_evidence('lamp')
                self.assertTrue({failure,accepted,success}.issubset({n['id'] for n in review}))
                o=w.observe(14)
                o.update(thinkingDepth='deep',experienceReview=dict(episodes=review))
                facts=brain.resident_context(o)['experienceReview']['recentOperations']
                self.assertEqual(len(facts[0]['evidence']),2)
                self.assertEqual(facts[0]['evidence'][0]['confidence'],'input accepted')
                self.assertEqual(facts[0]['evidence'][1]['confidence'],'unknown')
                self.assertEqual(facts[1]['evidence'][0]['confidence'],'observed')
                self.assertEqual(facts[2]['evidence'][0]['confidence'],'observed failure')
                saved=w.vault.apply({'action':'memory','target':'save','note':dict(title='Lamp switch skill',kind='skill',body='Switch lamp; check the actual lamp state rather than the accepted command.',links=[success,accepted,failure])},15)
                self.assertTrue(saved.startswith('Saved note'))
            w.db.close()
            w=World(db,16,portrait=True,silk=True)
            try:
                skills=w.vault.learning_skills('lamp')
                self.assertEqual(skills[0]['title'],'Lamp switch skill')
                self.assertTrue({failure,accepted,success}.issubset({n['id'] for n in w.vault._get(skills[0]['id'])['links']}))
                o=w.observe(17);o.update(thinkingDepth='quick',learnedSkills=skills)
                self.assertIn('learnedSkills',brain.resident_context(o))
                self.assertNotIn('experienceReview',brain.resident_context(o))
            finally:w.db.close()

    def test_actual_physical_transition_reaches_learning_context_and_vault(self):
        with tempfile.TemporaryDirectory() as tmp:
            w=World(pathlib.Path(tmp)/'room.sqlite',10,portrait=True,silk=True)
            try:
                w.autonomous_resident=True
                w.begin(dict(action='sit',target='',intent='sit',text=''),11,resident=True)
                for t in range(12,40):
                    w.tick(t)
                    if not w.s['activity']:break
                self.assertEqual(w.s['posture'],'sitting')
                event=w.s['residentMind']['observations'][-1]
                self.assertEqual(event['before']['posture'],'standing')
                self.assertEqual(event['after']['posture'],'sitting')
                o=w.observe(40);o.update(thinkingDepth='deep',attention='Sit')
                brain.resident_learning_context(w,o,'Sit','deep')
                review=brain.resident_context(o)['experienceReview']
                self.assertIn('posture=standing → sitting',str(review['episodes']))
                result,=[r for group in review['history']['events'] for r in group['records']
                         if r.get('kind')=='action result' and r.get('operation')==event['operation']]
                self.assertEqual(result['physicalEffect']['changes']['posture'],
                                 {'before':'standing','after':'sitting'})
            finally:w.db.close()

    def test_quick_self_orientation_remains_owner_editable_and_independent(self):
        import resident_interface
        cfg={'personality':'Private persona text'}
        default=brain.default_resident_prompt(cfg)
        quick=resident_interface.render_system_prompt(default,'quick',True,'Owner custom text')
        self.assertIn('What has changed?',quick)
        self.assertIn('What matters to me now?',quick)
        self.assertIn('Private persona text',quick)
        self.assertIn('Owner custom text',quick)
        self.assertNotIn('What has changed?',resident_interface.render_system_prompt(default,'deep',True,''))
        custom=default.replace('What has changed?','Owner-edited quick question')
        self.assertIn('Owner-edited quick question',resident_interface.render_system_prompt(custom,'quick',True,''))
        self.assertNotIn('What has changed?',resident_interface.render_system_prompt(custom,'quick',True,''))
        self.assertIn('goals',resident_interface.schema({'wait':[]},{})['properties'])
        self.assertIn('intention',resident_interface.schema({'wait':[]},{})['properties'])
        self.assertEqual(resident_interface.schema({'wait':[]},{})['required'],['operation'])

    def test_critical_assessment_is_advice_shared_without_action_gate(self):
        import resident_interface
        import resident_experience as h
        with tempfile.TemporaryDirectory() as td:
            w=World(pathlib.Path(td)/'room.sqlite',10,portrait=True)
            try:
                with w.db:h.put(w.db,dict(kind='action result',action='phone',target='type',at=11,confidence='input accepted',observation='Android type',parameters={'textCharacters':25}))
                o=w.observe(12);o.update(thinkingDepth='critical',thoughtLane=3)
                brain.resident_learning_context(w,o,'','critical')
                body,guide,ctx,content=brain.resident_payload(dict(model='local',vision=False,personality=''),o,None,None,None,'local',None)
                self.assertIn('What did I expect? What actually happened?',guide)
                self.assertEqual(ctx['criticalEvidence']['events'][0]['parameters']['textCharacters'],25)
                variants=body['response_format']['json_schema']['schema']['properties']['operation']['oneOf']
                actions={a for v in variants for a in v['properties']['action']['enum']}
                self.assertIn('review_progress',actions);self.assertIn('walk',actions)
                w.s.setdefault('residentMind',{})
                assessment=wm.share_critical_assessment(w.s['residentMind'],o,'assessment-token',13,'Input accepted, but no external delivery was observed.')
                self.assertEqual(assessment['evidenceIds'],[1])
                with w.db:w.persist()
                fresh=w.observe(14);fresh['thinkingDepth']='quick'
                projection=brain.resident_context(fresh)
                self.assertEqual(projection['criticalAssessment']['assessment'],assessment['assessment'])
                self.assertIn('not a command',projection['criticalAssessment']['meaning'])
                self.assertNotIn('review_progress',projection['available'])
                self.assertEqual(resident_interface.schema({'wait':[]},{})['required'],['operation'])
                newer=w.observe(15);wm.share_critical_assessment(w.s['residentMind'],newer,'new',16,'A different observation.')
                wm.share_critical_assessment(w.s['residentMind'],o,'old',17,'Delayed older assessment.')
                self.assertEqual(w.s['residentMind']['criticalAssessment']['thoughtId'],'new')
            finally:w.db.close()

    def test_memory_save_requires_real_note_payload(self):
        import resident_interface
        schema=resident_interface.schema({'memory':['save','recall','revise','archive']},{})
        def walk(value):
            if isinstance(value,dict):
                yield value
                for v in value.values():yield from walk(v)
            elif isinstance(value,list):
                for v in value:yield from walk(v)
        save=[v for v in walk(schema) if v.get('properties',{}).get('action',{}).get('enum')==['memory'] and v.get('properties',{}).get('target',{}).get('enum')==['save']]
        self.assertEqual(len(save),1)
        self.assertIn('note',save[0]['required'])
        self.assertIn('body',save[0]['properties']['note']['required'])
        self.assertNotIn('title',save[0]['properties']['note']['required'])

if __name__=='__main__':unittest.main()
