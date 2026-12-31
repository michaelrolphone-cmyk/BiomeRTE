"""Replay evidence through the real indexes and notebook without a live device."""
import json
import sqlite3
from types import SimpleNamespace
import unittest

import resident_dream as dream
import resident_experience as history
import resident_spatial as spatial
from vault import Vault


class DelegationRecall(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.vault = Vault(self.db, ':memory:')
        self.mind = {}
        self.world = SimpleNamespace(db=self.db, vault=self.vault, s={'residentMind':self.mind})
        history.initialize(self.db, self.world.s)
        self.night = dict(sleepWindow=dict(id='day', previousEnd=1, start=1000))

    def event(self, kind, at, **fields):
        history.put(self.db, dict(kind=kind, at=at, **fields))
        return self.db.execute('SELECT max(seq) FROM resident_experience_events').fetchone()[0]

    def view(self, cue, budget=2048):
        while True:
            view = spatial.view(self.db, self.mind, cue, budget)
            if 'indexedThrough' not in view:
                self.assertLessEqual(len(history.encode(view).encode()), budget)
                return view

    def test_contrasting_result_survives_many_later_identical_methods(self):
        cases = [('bind journal','adjust','tension','observed failure'),
                 ('rotate reflector','turn','pivot','not executed'),
                 ('send greeting','text','friend','unknown'),
                 ('sort samples','shift','tray','observed failure')]
        for j,(topic,action,target,finding) in enumerate(cases):
            for i in range(150):
                fields = dict(action=action, target=target, operation=f'op{j}-{i}')
                self.event('decision and dispatch result', 2*i, intent=topic, outcome='started', **fields)
                self.event('action result', 2*i+1, confidence=finding if i==50 else 'observed',
                           worldBefore={'angle':0}, worldAfter={'angle':0}, parameters={'x':11+i}, **fields)
            view = self.view(topic)
            first, contrast = view['regions'][:2]
            self.assertEqual(first['eventId'], j*300+299)
            self.assertEqual(contrast["lookup"], f"experience:{contrast['eventId']}")
            decision, receipt = contrast['records']
            self.assertEqual((decision['id'], receipt['id']), (j*300+101, j*300+102))
            self.assertEqual((receipt['confidence'], receipt['parameters']), (finding, {'x':61}))
            if action == 'text':
                self.assertNotIn('physicalEffect', receipt)
            else:
                self.assertEqual(receipt['physicalEffect']['status'], 'unchanged')
        self.assertEqual(self.mind, {})
        self.assertEqual(self.vault.stats()['active'], 0)
        # Explicit feedback must still win over an inferred contrast.
        spatial.apply(self.db, self.mind, {'feedback':[{'eventId':contrast['eventId'],'value':-1}]},
                      {'spatialAttention':view}, 'rating', 400)
        self.assertNotIn(contrast['eventId'], [r['eventId'] for r in self.view(topic)['regions']])

    def test_intention_recalls_distinct_methods_without_shared_words_or_goal_ids(self):
        self.event('resident physical goal', 2, goalId='first', intent='glaze bowl', intentionId='same')
        old = self.event('action result', 3, operation='separate', goalId='second', intentionId='same',
                         action='dip', confidence='observed failure')
        for i in range(140):
            self.event('action result', 4+i, goalId='later', intentionId='same', operation=str(i),
                       action='brush', confidence='observed')
        view = self.view('glaze bowl', 1600)
        regions = {r['eventId']:r for r in view['regions']}
        self.assertEqual(regions[old]['association'], dict(eventId=1, via='intentionId'))
        self.assertEqual(regions[old]['records'][0]['confidence'], 'observed failure')

    def test_cross_page_operation_evidence_and_linked_skill_survive_changed_vocabulary(self):
        op = 'same operation'
        prior = self.event('decision and dispatch result', 10, operation=op, intent='topaz',
                           action='twist', expectedEffect='centered')
        self.event('action result', 11, operation='other', action='twist', confidence='observed')
        self.event('action result', 1001, operation=op, action='private')
        failed = self.event('action result', 12, operation=op, action='twist', confidence='observed failure',
                            worldBefore={'yaw':0}, worldAfter={'yaw':0})
        skill = 'Compare reference marks before changing direction.'
        self.vault.apply(dict(action='memory', target='save', note=dict(kind='skill', title='Orientation',
                         body=skill, experienceRefs=[failed])), 30, writer='deep thought')
        self.assertEqual(self.vault.learning_skills('topaz'), [])
        self.mind['sleepReview'] = dict(id='day', start=1000, through=3, pages=1)
        page = dream.context(self.world, self.night, 16384)
        self.assertEqual([r['id'] for r in page['earlierInOperation']], [prior])
        self.assertEqual([r['id'] for r in page['history']['events']], [failed])
        linked, = page['notebook']
        self.assertEqual((linked['note'],linked['kind']), (skill, 'candidate skill'))
        finding, = linked['sourceFindings']
        self.assertEqual((finding['id'],finding['endpoint']), (failed,'unchanged'))
        self.assertNotIn('private', json.dumps(page))
        # Only an explicit revision changes the note, and source links
        # from that earlier wording alone cannot validate the new idea.
        def recall(exclude=()):
            chart = self.view('topaz')
            before = len(history.encode(chart).encode())
            spatial.attach_knowledge(self.db, chart, 512, exclude=exclude)
            self.assertLessEqual(len(history.encode(chart).encode()) - before, 512)
            return [k for r in chart['regions'] for k in r.get('linkedKnowledge', [])]
        self.assertEqual(recall()[0]['note'], skill)
        self.assertEqual(recall(exclude=[linked['id']]), [])
        self.vault.apply(dict(action='memory', target='revise', note=dict(id=linked['id'],
                              body='Look for exceptions.')), 31, writer='sleep review')
        self.assertEqual(recall()[0]['relation'], 'related only')
        self.assertNotIn('note', recall()[0])
        self.assertEqual(dream.context(self.world, self.night, 16384)['notebook'], [])

    def test_critical_and_deep_do_not_replay_obsolete_lookup_payloads(self):
        self.event('decision and dispatch result', 10, operation='lookup', action='context_lookup',
                   feedback={'reference':'memory:7','record':{'note':'stale prose'}})
        self.event('decision and dispatch result', 11, operation='other', action='transfer',
                   feedback={'ok':False})
        deep = history.paired_review(self.db, 0, 4096)
        critical = history.recent_for_assessment(self.db, 4096)
        for page in (deep, critical):
            self.assertNotIn('stale prose', history.encode(page))
            self.assertIn('memory:7', history.encode(page))
            self.assertIn('"ok":false',history.encode(page))
        self.assertIn('stale prose', history.encode(history.review(self.db, 0, 4096)))

    def test_many_citations_preserve_counterexamples_under_note_budget(self):
        refs = [self.event('action result', i, operation=str(i), action='tilt',
                           confidence='observed failure' if i==17 else 'observed',
                           worldBefore={'yaw':0}, worldAfter={'yaw':0 if i==17 else 1}) for i in range(50)]
        self.vault.apply(dict(action='memory', target='save', note=dict(kind='skill', title='Slope',
                         body='Angles may change with load.', experienceRefs=refs)), 100)
        skill, = self.vault.learning_skills('slope')
        self.assertEqual(skill['experienceRefs'], refs)
        good, bad = skill['sourceFindings']
        self.assertEqual(good['citations'], 49)
        self.assertEqual((bad['id'], bad['confidence']), (refs[17], 'observed failure'))
        self.assertEqual(skill['kind'], 'candidate skill')

    def test_backfill_never_hides_new_receipts_and_reset_removes_derived_index(self):
        for i in range(310):
            self.event('action result', i, operation=str(i), target='stencil')
        self.view('stencil')
        self.db.execute('DELETE FROM resident_spatial_methods')
        fresh = self.event('action result', 311, operation='new', target='basalt')
        view = spatial.view(self.db, self.mind, 'basalt', 1024)
        self.assertEqual(view['regions'][0]['eventId'], fresh)
        self.assertLess(self.db.execute('SELECT count(*) FROM resident_spatial_methods').fetchone()[0], 310)
        self.db.execute('DELETE FROM resident_experience_events WHERE seq=1')
        self.assertIsNone(self.db.execute('SELECT seq FROM resident_spatial_methods WHERE seq=1').fetchone())
        spatial.reset(self.db, self.mind)
        self.assertIsNone(self.db.execute('SELECT seq FROM resident_spatial_methods').fetchone())


if __name__ == '__main__':
    unittest.main()
