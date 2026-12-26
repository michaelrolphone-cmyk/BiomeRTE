"""Offline retrieval and learning over the same journal used by the Room."""
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

import resident_experience as history
import resident_spatial as spatial


class SpatialAttention(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'room.sqlite'
        self.mind = {}
        self.connect()
        self.db.execute(f'CREATE TABLE {history.TABLE}(seq INTEGER PRIMARY KEY AUTOINCREMENT,'
                        'identity TEXT UNIQUE NOT NULL,body TEXT NOT NULL)')

    def connect(self):
        self.db = sqlite3.connect(self.path)
        self.addCleanup(self.db.close)

    def event(self, **fields):
        history.put(self.db, fields)
        return self.db.execute(f'SELECT max(seq) FROM {history.TABLE}').fetchone()[0]

    def view(self, topic='', budget=3072):
        return spatial.view(self.db, self.mind, topic=topic, byte_budget=budget)

    def update(self, snapshot, **data):
        return spatial.apply(self.db, self.mind, data, {'spatialAttention': snapshot}, 'thread', 12)

    def ids(self, v):
        return [r['eventId'] for r in v['regions']]

    def test_rare_topic_after_many_intervening_moves(self):
        ident = self.event(kind='action result', operation='rare', target='brush', action='move_object')
        for i in range(89):
            self.event(kind='action result', operation=str(i), target='book', action='move_object')
        v = self.view('brush', 32768//12)
        self.assertEqual(self.ids(v)[0], ident)
        self.assertTrue(all(0 <= p <= 1 for r in v['regions'] for p in r['xy']))
        self.assertLessEqual(len(history.encode(v).encode()), 32768//12)
        self.assertFalse(self.mind)
        self.assertEqual(v, self.view('brush', 32768//12))

    def test_receipts_join_exact_operation_including_delayed_results(self):
        ids = []
        for op in ('a', 'b'):
            ids.append(self.event(kind='decision and dispatch result', operation=op,
                target='brush', expectedEffect='On floor', outcome='started', intentionId='i-'+op))
        before = {'placement': {'brush':'desk'}}
        for op in ('b', 'a'):
            self.event(kind='action result', operation=op, target='brush', worldBefore=before,
                       worldAfter={'placement':{'brush':'floor'}} if op == 'a' else before)
        regions = self.view('brush')['regions']
        self.assertCountEqual([r['eventId'] for r in regions], ids)
        for region in regions:
            decision, receipt = region['records']
            self.assertEqual(decision['operation'], receipt['operation'])
            self.assertEqual(decision['expectedEffect'], 'On floor')
            self.assertNotIn('expectedEffect', receipt)
            self.assertEqual(receipt['physicalEffect']['status'],
                             'changed' if decision['operation']=='a' else 'unchanged')

    def test_identity_and_snapshot_selection_do_not_follow_reordering(self):
        a = self.event(kind='observation', actor='owner', target='Michaela', text='raw conversation')
        b = self.event(kind='observation', actor='coach', target='Michaela')
        old = self.view()
        self.assertNotIn('raw conversation', json.dumps(old))
        unseen = self.event(kind='observation', actor='Michaela', target='owner')
        self.assertFalse(self.update(old, eventId=unseen))
        self.assertFalse(self.update(old, eventId=True))
        self.assertTrue(self.update(old, eventId=a))
        self.assertFalse(self.update(old, eventId=b))
        first = self.view()['regions'][0]
        self.assertEqual(first['xy'], [.5, .5])
        self.assertEqual(first['eventId'], a)
        self.assertEqual(first['records'][0]['actor'], 'owner')

    def test_learning_follows_choice_and_optional_ratings_across_restart(self):
        a = self.event(operation='past', target='brush')
        b = self.event(operation='other', target='brush')
        original = self.view('brush')
        self.assertEqual(self.ids(original)[0], b)
        self.assertTrue(self.update(original, eventId=a))
        self.assertTrue(self.update(self.view(), clear=True))
        self.db.commit()
        self.db.close()
        self.mind = json.loads(json.dumps(self.mind))
        self.connect()
        learned = self.view('brush')
        self.assertEqual(self.ids(learned)[0], a)
        self.assertTrue(self.update(learned, feedback=[{'eventId':a,'value':-1}]))
        self.assertEqual(self.ids(self.view('brush'))[0], b)
        self.assertTrue(self.update(self.view('brush'), feedback=[{'eventId':a,'value':0}]))
        self.assertEqual(self.ids(self.view('brush')), self.ids(original))
        self.assertFalse(self.update(learned, feedback=[{'eventId':a,'value':1}]))
        self.assertEqual(self.ids(self.view('brush')), self.ids(original))

    def test_slow_feedback_learns_only_its_own_cue_without_steering(self):
        a = self.event(operation='one', target='book')
        b = self.event(operation='two', target='book')
        old = self.view('book')
        self.update(old, topic='light')
        self.assertTrue(self.update(old, eventId=b, feedback=[{'eventId':a,'value':1}]))
        self.assertEqual(self.view()['focus'], {'topic':'light'})
        self.update(self.view(), clear=True)
        self.assertEqual(self.ids(self.view('book'))[0], a)
        self.assertEqual(self.ids(self.view('light'))[0], b)

    def test_index_pages_reset_and_no_cross_room_state(self):
        for i in range(200):
            self.event(target='stone', operation=str(i))
        v = self.view('stone', 1024)
        self.assertIn('indexedThrough', v)
        self.assertNotIn('indexedThrough', self.view('stone', 1024))
        self.assertTrue(self.update(v, eventId=self.ids(v)[0]))
        with sqlite3.connect(':memory:') as other:
            other.execute(f'CREATE TABLE {history.TABLE}(seq INTEGER PRIMARY KEY,body TEXT)')
            self.assertEqual(spatial.view(other, {})['regions'], [])
        spatial.reset(self.db, self.mind)
        self.assertFalse(self.mind)
        for table in ('events', 'bins', 'links', 'terms'):
            self.assertEqual(self.db.execute(f'SELECT count(*) FROM resident_spatial_{table}').fetchone()[0],0)
        self.db.execute(f'DELETE FROM {history.TABLE}')
        self.assertEqual(self.view()['regions'], [])
        self.assertFalse(self.update(v, eventId=self.ids(v)[0]))

    def test_projection_links_to_oversized_records_without_claiming_result(self):
        big = self.event(operation='one', kind='decision', expectedEffect='large'*3000)
        v = self.view('large', 512)
        self.assertEqual(self.ids(v), [big])
        self.assertLessEqual(len(history.encode(v).encode()), 512)
        self.assertEqual(v['regions'][0]['recordCount'], 1)
        self.assertNotIn('expectedEffect', history.encode(v))
        self.assertEqual(len(history.review(self.db, 0, 10)['events'][0]['expectedEffect']), 15000)

    def test_omit_or_invalid_update_is_inert(self):
        v = self.view()
        self.assertFalse(self.update(v))
        self.assertFalse(self.update(v, eventId='1'))
        self.assertFalse(self.update(v, feedback=[None, {'value': True}, {'eventId': 123, 'value': 1}]))
        self.assertFalse(self.mind)

    def test_oversized_episode_keeps_latest_receipt_distinct_from_forecast(self):
        original = self.event(operation='tap', kind='decision', expectedEffect='forecast '*3000)
        actual = self.event(operation='tap', kind='action result', status='outcome-unknown',
                            executed=None, goalOutcome='unverified', observation='large '*5000)
        view = self.view('forecast', 512)
        region = view['regions'][0]
        self.assertEqual(region['eventId'], original)
        self.assertEqual(region['recordCount'], 2)
        self.assertEqual(region['records'][-1]['id'], actual)
        self.assertIsNone(region['records'][-1]['executed'])
        self.assertEqual(region['records'][-1]['goalOutcome'], 'unverified')
        self.assertLessEqual(len(history.encode(view).encode()), 512)

    def test_recall_following_operation_even_if_failed_without_reward_or_identity_merge(self):
        anchor = self.event(target='lamp', actor='coach')
        self.update(self.view(), eventId=anchor)
        first = self.event(operation='one', attentionEventId=anchor, goalId='new', goalRevision=4,
                           kind='decision and dispatch result', actor='resident', target='brush')
        self.event(operation='one', attentionEventId=anchor, goalId='new', goalRevision=4,
                   kind='action result', actor='resident', target='brush', confidence='observed failure')
        self.event(operation='two', kind='action result', actor='resident', target='brush')
        view = self.view()
        self.assertEqual(self.ids(view)[:2], [anchor, first])
        records = view['regions'][1]['records']
        self.assertEqual(len(records), 2)
        self.assertEqual(records[-1]['confidence'], 'observed failure')
        self.assertEqual(records[-1]['attentionEventId'], anchor)
        self.assertEqual(records[-1]['goalRevision'], 4)
        self.assertEqual(records[-1]['actor'], 'resident')
        count, = self.db.execute("SELECT count(*) FROM resident_spatial_links WHERE cue=?",
                                 ('e:' + str(anchor),)).fetchone()
        self.assertEqual(count, 1)

    def test_rating_without_a_topic_is_scoped_to_unfocused_view(self):
        a = self.event(operation='first', target='item')
        b = self.event(operation='second', target='item')
        self.update(self.view(), feedback=[dict(eventId=a, value=1)])
        self.assertEqual(self.ids(self.view()), [a, b])
        self.assertEqual(self.ids(self.view('item')), [b, a])

    def test_shared_intention_recovers_an_outcome_with_no_matching_terms(self):
        for topic in ('replant hollyhock', 'canvas pigments', 'calibrate sensor', 'listen album'):
            with self.subTest(topic=topic):
                self.db.execute(f'DELETE FROM {history.TABLE}')
                plan = self.event(operation='first', intent=topic, action='think', intentionId='shared')
                result = self.event(operation='second', observation='supply unavailable',
                                    kind='action result', action='check', intentionId='shared',
                                    confidence='observed failure')
                for i in range(152):
                    self.event(operation=str(i), intent='prepare project', action='think', target=str(i))
                self.view(topic, 1024)  # first incremental page
                v = self.view(topic, 1024)
                self.assertEqual(self.ids(v), [plan, result])
                receipt = v['regions'][1]
                self.assertEqual(receipt['association'], dict(eventId=plan, via='intentionId'))
                self.assertEqual(receipt['records'][0]['confidence'], 'observed failure')
                self.assertLessEqual(len(history.encode(v).encode()), 1024)
                self.assertFalse(self.mind)
                self.assertEqual(self.db.execute('SELECT count(*) FROM resident_spatial_links').fetchone()[0], 0)

    def test_hash_collision_cannot_displace_exact_subject(self):
        original = self.event(kind='action result', target='stencil', action='paint',
                              observation='On wood, under the table near glass beads, opposite the windowsill in afternoon shade')
        for i in range(200):
            self.event(target=f'item{i}')
        self.assertEqual(self.ids(self.view('stencil', 4096)), [original])

    def test_current_message_and_other_lane_can_recall_without_overwriting_focus(self):
        old = self.event(target='prism')
        new = self.event(target='kite')
        self.update(self.view('prism'), topic='prism', eventId=old)
        saved = json.loads(json.dumps(self.mind))
        note = {'id': 17, 'from': 'owner', 'text': 'What about the kite? Private words.'}
        cue = spatial.current_cue({'incomingMessages':[note]}, 'prism', {'state':'active','goal':'prism'})
        v = self.view(cue)
        self.assertEqual(self.ids(v)[0], new)
        self.assertEqual(v['focus'], {'messageId':17})
        self.assertNotIn('Private words', history.encode(v))
        self.assertEqual(self.ids(self.view('kite'))[0], new)
        self.assertEqual(self.ids(self.view())[0], old)
        self.assertEqual(self.mind, saved)
        self.update(v, topic='kite')
        self.assertEqual(self.ids(self.view())[0], new)
        self.update(self.view(), clear=True)
        self.assertEqual(self.ids(self.view('prism'))[0], old)

    def test_transport_omitted_message_does_not_teach_a_rating(self):
        event = self.event(target='glider')
        obs = {'incomingMessages':[{'id':8, 'from':'owner', 'text':'glider'}],
               'transportObservedMessageIds':[]}
        obs['spatialAttention'] = self.view(spatial.current_cue(obs))
        rating = {'feedback':[{'eventId':event, 'value':1}]}
        self.assertFalse(spatial.apply(self.db, self.mind, rating, obs, 'unseen', 12))
        self.assertFalse(self.db.execute('SELECT * FROM resident_spatial_links').fetchall())
        obs['transportObservedMessageIds'] = [8]
        self.assertTrue(spatial.apply(self.db, self.mind, rating, obs, 'seen', 13))
        self.assertEqual(self.db.execute('SELECT value FROM resident_spatial_links').fetchall(), [(1.,)])

    def test_one_thought_can_have_distinct_operators_and_receipts(self):
        choice = self.event(thoughtId='one', action='think', intent='find a bookmark')
        actual = self.event(thoughtId='one', operation='second', action='move_object',
                            kind='action result', target='book', observation='object unchanged')
        self.event(intentionId='one', target='lamp')
        v = self.view('bookmark')
        self.assertEqual(self.ids(v), [choice, actual])
        self.assertEqual(v['regions'][1]['association'], dict(eventId=choice, via='thoughtId'))
        self.assertNotIn('operation', v['regions'][0]['records'][0])

    def test_successful_lookup_teaches_association_but_rejected_or_forged_reference_does_not(self):
        for n, outcome, wrong in [(1, 'context recalled', False), (2, 'not executed', False),
                                  (3, 'context recalled', True)]:
            target = self.event(operation=f'source{n}', observation='supplies running low')
            ref = f'experience:{target}'
            question = self.event(action='context_lookup', intent=f'planning{n}', target=ref,
                                  outcome=outcome, feedback={'reference':ref,'record':{'id':target+int(wrong)}})
            v = self.view(f'planning{n}')
            if n == 1:
                self.assertEqual(self.ids(v), [question, target])
                self.assertEqual(v['regions'][1]['association'], {'via':'lookup','eventId':question})
                self.update(v, feedback=[{'eventId':target, 'value':0}])
                self.assertNotIn('association', self.view('planning1')['regions'][1])
            else:
                self.assertEqual(self.ids(v), [question])
        self.db.execute(f'DELETE FROM {history.TABLE} WHERE seq=?', (question,))
        self.assertIsNone(self.db.execute('SELECT seq FROM resident_spatial_trace WHERE seq=?', (question,)).fetchone())

    def test_existing_index_backfill_keeps_feedback_and_execution_status(self):
        request = self.event(goalId='alpha', intent='rotate reflector', thoughtId='one')
        notice = self.event(goalId='alpha', thoughtId='two', status='no-operation',
                            executed=False, goalOutcome='unverified', kind='physical selection')
        self.event(intentionId='alpha', target='unrelated')
        self.update(self.view('reflector'), feedback=[{'eventId':request, 'value':1}])
        # Simulate an existing index with explicit resident feedback.
        self.db.execute('DELETE FROM resident_spatial_trace')
        self.db.commit()
        self.db.close()
        self.connect()
        v = self.view('reflector')
        self.assertEqual(self.ids(v), [request, notice])
        row = v['regions'][1]['records'][0]
        self.assertEqual((row['status'], row['executed'], row['goalOutcome']),
                         ('no-operation', False, 'unverified'))
        self.assertEqual(self.db.execute('SELECT value FROM resident_spatial_links').fetchall(), [(1.,)])
        spatial.reset(self.db, self.mind)
        self.assertFalse(self.db.execute('SELECT * FROM resident_spatial_trace').fetchall())
