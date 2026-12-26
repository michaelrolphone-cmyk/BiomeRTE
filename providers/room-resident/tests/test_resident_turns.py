import json
import sqlite3
import unittest

import resident_context_data as context
import resident_turns as turns
import resident_working_memory as memory
import resident_room_receipts as receipts


class Conversation(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.execute('CREATE TABLE messages(id INTEGER PRIMARY KEY,sender,body,stamp,photo)')
        receipts.init(self.db);receipts.establish_legacy_watermark(self.db,0)
        self.mind = {}
        self.owner = self.message('owner', 'Where is the brush?')

    def message(self, sender, body):
        return self.db.execute('INSERT INTO messages(sender,body,stamp) VALUES(?,?,1)',
                               (sender, body)).lastrowid

    def observe(self, perceived=0):
        receipts.perceived(self.db,[r[0] for r in self.db.execute("SELECT id FROM messages WHERE sender IN ('owner','coach') AND id<=?",(perceived,))],thought='fixture',at=1)
        chronology, messages = context.room_turns(self.db, perceived)
        obs = dict(roomTurns=chronology, roomTurnMessages=messages)
        turns.project(self.db, self.mind, obs)
        return obs

    def thread(self, obs, mid):
        return next(row for row in obs['roomTurns']['threads'] if row['messageId'] == mid)

    def deliver(self,mind,ids,outgoing):
        turns.delivered(mind,ids,outgoing);receipts.record_reply(self.db,outgoing,ids)

    def note(self, obs, mid, state):
        turns.apply(self.mind, {'turnUpdates': [{'messageId': mid, 'state': state}]}, obs)

    def test_coach_interjection_neither_answers_nor_invalidates_owner(self):
        original = self.observe()
        turns.apply(self.mind, {'action': 'review_experience'}, original)
        coach = self.message('coach', 'Good morning')
        observed = self.observe(self.owner)
        self.assertTrue(self.thread(observed, self.owner)['perceived'])
        self.assertFalse(self.thread(observed, coach)['perceived'])
        reply = self.message('resident', 'Good morning!')
        self.deliver(self.mind, [coach], reply)
        after = self.observe(coach)
        self.assertEqual(after['roomTurns']['incomingAfterLastResidentMessage'], [])
        self.assertEqual(self.thread(after, self.owner)['state'], 'unmarked')
        self.assertEqual(self.thread(after, coach)['lastReplyId'], reply)
        ids = turns.reply_ids(original, [self.owner])
        self.assertIsNone(turns.conflict(self.db, self.mind, original, ids))
        self.assertIsNotNone(turns.conflict(self.db, self.mind, observed, [coach]))

    def test_concurrent_answer_and_deliberate_followup(self):
        obs = self.observe()
        first = self.message('resident', 'I last saw it on my desk')
        self.deliver(self.mind, [self.owner], first)
        self.mind = json.loads(json.dumps(self.mind))
        self.assertIsNotNone(turns.conflict(self.db, self.mind, obs, [self.owner]))
        self.note(obs, self.owner, 'open')
        fresh = self.observe(self.owner)
        self.assertIsNone(turns.conflict(self.db, self.mind, fresh, [self.owner]))
        self.assertEqual(self.thread(fresh, self.owner)['state'], 'replied')
        second = self.message('resident', 'I found it behind the lamp')
        self.deliver(self.mind, [self.owner], second)
        self.note(self.observe(), self.owner, 'open')
        # Receipt replay must not undo a deliberate reopen.
        self.deliver(self.mind, [self.owner], first)
        record = self.thread(self.observe(), self.owner)
        self.assertEqual((record['lastReplyId'], record['replyCount'], record['state']),
                         (second, 2, 'open'))

    def test_unlinked_speech_and_explicit_multi_turn_reply(self):
        coach = self.message('coach', 'Where did you put it?')
        obs = self.observe()
        for links in (None, []):
            ids = turns.reply_ids(obs, links)
            self.deliver(self.mind, ids, self.message('resident', 'A separate thought'))
        self.assertEqual(self.mind, {})
        ids = turns.reply_ids(obs, [coach, coach, self.owner])
        self.assertEqual(ids, [self.owner, coach])
        answer = self.message('resident', 'It is by the lamp')
        self.deliver(self.mind, ids, answer)
        after = self.observe(coach)
        self.assertEqual([self.thread(after, i)['from'] for i in ids], ['owner', 'coach'])
        self.assertTrue(all(self.thread(after, i)['lastReplyId'] == answer for i in ids))

    def test_unobserved_external_and_changed_authors(self):
        resident = self.message('resident', 'My own words')
        obs = self.observe()
        future = self.message('owner', 'Later')
        for invalid in ([True], [self.owner, future], [resident], [0], '1', [{}]):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                turns.reply_ids(obs, invalid)
        self.note(obs, future, 'open')
        self.note(obs, self.owner, 'replied')
        self.assertEqual(self.mind, {})
        self.db.execute("UPDATE messages SET sender='coach' WHERE id=?", (self.owner,))
        self.assertIsNotNone(turns.conflict(self.db, self.mind, obs, [self.owner]))
        self.db.execute('DELETE FROM messages WHERE id=?', (self.owner,))
        self.assertIsNotNone(turns.conflict(self.db, self.mind, obs, [self.owner]))

    def test_state_is_advisory_and_snapshot_scoped(self):
        obs = self.observe()
        self.note(obs, self.owner, 'deferred')
        self.note(obs, self.owner, 'resolved')
        self.assertEqual(self.thread(self.observe(), self.owner)['state'], 'deferred')
        self.note(self.observe(), self.owner, 'resolved')
        closed = self.observe()
        self.assertEqual(self.thread(closed, self.owner)['state'], 'resolved')
        self.assertIsNone(turns.conflict(self.db, self.mind, closed, [self.owner]))
        turns.apply(self.mind, {'action': 'text', 'replyToMessageIds': [self.owner],
                                'turnUpdates': [{'messageId': self.owner, 'state': 'open'}]}, closed)
        self.assertEqual(self.thread(self.observe(), self.owner), self.thread(closed, self.owner))
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM messages').fetchone()[0], 1)

    def test_classified_question_does_not_invalidate_a_concurrent_reply(self):
        obs = self.observe()
        question = dict(messageId=self.owner, kind='question', meaning='Asks about brush location')
        decision = dict(inputInterpretations=[question])
        turns.apply(self.mind, decision, obs)
        self.assertEqual(decision['inputInterpretations'], [question])
        self.assertIsNone(turns.conflict(self.db, self.mind, obs, [self.owner]))
        self.deliver(self.mind, [self.owner], self.message('resident', 'On the desk.'))
        turns.apply(self.mind, decision, obs)  # late worker handling the same question
        latest = self.message('owner', 'Another topic')
        self.assertNotIn(self.owner, [m['id'] for m in self.observe(latest)['roomTurnMessages']])

    def test_no_import_of_old_or_invalid_question_interpretations(self):
        obs = self.observe()
        previous = dict(messageId=self.owner, kind='question', meaning='Old question')
        memory.apply(self.mind, dict(inputInterpretations=[previous]), obs, 1, 'old', 2)
        latest = self.message('owner', 'New topic')
        turns.apply(self.mind, dict(inputInterpretations=[
            dict(previous, messageId=latest), dict(previous, messageId=True),
            dict(previous, meaning='  '), dict(previous, meaning=123)]), obs)
        self.assertNotIn('roomThreads', self.mind)
        self.assertEqual({m['id'] for m in self.observe(latest)['roomTurnMessages']}, {latest,self.owner})

    def test_reinterpreted_question_is_no_longer_recalled_as_one(self):
        for kind in ('question', 'conversation'):
            obs = self.observe()
            item = dict(messageId=self.owner, kind=kind, meaning='My interpretation')
            decision = dict(inputInterpretations=[item])
            turns.apply(self.mind, decision, obs)
            memory.apply(self.mind, decision, obs, 1, kind, 2)
        latest = self.message('owner', 'New topic')
        self.assertEqual({m['id'] for m in self.observe(latest)['roomTurnMessages']}, {latest,self.owner})

    def test_retained_turns_remain_available_without_copying_the_transcript(self):
        older = []
        for i in range(7):
            mid = self.message('coach' if i % 2 else 'owner', 'Remember %d' % i)
            older.append(mid)
            self.note(self.observe(mid), mid, 'deferred')
        self.message('coach', 'A new comment')
        latest = self.message('owner', 'A new topic')
        seen = set()
        for _ in range(4):
            obs = self.observe(latest)
            self.assertGreaterEqual(len(obs['roomTurnMessages']),len(older))
            seen.update(row['id'] for row in obs['roomTurnMessages'] if row['id'] in older)
            context.correspondence(obs)
            messages, _ = context.wire_correspondence(obs)
            self.assertEqual(len(messages),len({m['id'] for m in obs['roomTurnMessages']}))
            turns.apply(self.mind, {}, obs)
        self.assertEqual(seen, set(older))
        self.assertNotIn('Remember', json.dumps(self.mind))


class RoomDelivery(unittest.TestCase):
    def test_question_survives_forty_intervening_messages_until_resolved(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from world import World
        import brain

        with TemporaryDirectory() as folder:
            world = World(Path(folder) / 'room.sqlite', 0, portrait=True)
            world.autonomous_resident = True
            try:
                mid = world.inbox('Tell me your favorite color', 'asking-color', 1)
                obs = world.observe(2)
                world.acknowledge_room_observation(obs['incomingMessages'])
                mind = world.s['residentMind']
                decision = dict(inputInterpretations=[
                    dict(messageId=mid, kind='question', meaning='Asking what color I like')])
                turns.apply(mind, decision, obs)
                memory.apply(mind, decision, obs, 1, 'noticed', 2)
                for i in range(40):
                    world.inbox('More conversation', 'new-topic-%d' % i, 3+i)
                world.acknowledge_room_observation(world.pending_room_messages())
                later = world.observe(45)
                context_view = brain.resident_context(later)
                self.assertEqual(context_view['incomingMessages'], [])
                self.assertEqual([m['text'] for k in ('roomTurnMessages','conversation','inputEvents','ownerInputHistory') for m in context_view.get(k,[]) if m['id'] == mid],
                                 ['Tell me your favorite color'])
                row = next(r for r in context_view['roomTurns']['threads'] if r['messageId'] == mid)
                self.assertEqual((row['state'], row['revision'], row['interpretedAs'], row['perceived']),
                                 ('unmarked', 0, 'question', True))
                turns.apply(mind, {'turnUpdates': [{'messageId': mid, 'state': 'resolved'}]}, later)
                self.assertIn(mid, memory.source_events(world.observe(46)))
                self.assertEqual(next(r for r in world.observe(46)['roomTurns']['threads'] if r['messageId']==mid)['state'],'resolved')
                self.assertEqual(world.db.execute(
                    "SELECT count(*) FROM messages WHERE sender='resident'").fetchone()[0], 0)
            finally:
                world.db.close()

    def test_one_effect_per_observation_across_workers_and_restart(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from world import World
        import brain
        import resident_interface

        with TemporaryDirectory() as folder:
            path = Path(folder) / 'room.sqlite'
            world = World(path, 0, portrait=True)
            world.autonomous_resident = True
            try:
                owner = world.inbox('Where is the brush?', 'owner-note', 1)
                obs = world.observe(2)
                props = resident_interface.schema({'room_message': ['Room chat']}, obs)['properties']
                self.assertEqual(props['turnUpdates'], turns.schema())
                variant = props['operation']['oneOf'][0]
                self.assertIn('replyToMessageIds', variant['properties'])
                self.assertNotIn('replyToMessageIds', variant['required'])
                answer = {'action': 'text', 'text': 'On the desk.', 'replyToMessageIds': [owner]}
                world.acknowledge_room_observation(obs['incomingMessages'])
                coach = world.inbox('Hi there', 'coach-note', 3, sender='coach')
                first = world.resident_correspondence(answer, obs, 4, operation='thought-1')
                self.assertTrue(first['ok'])
                replay = world.resident_correspondence(answer, obs, 5, operation='thought-1')
                self.assertEqual(replay['messageId'], first['messageId'])
                stale = world.resident_correspondence(dict(answer, text='On my desk.'), obs, 6,
                                                       operation='thought-2')
                self.assertFalse(stale['ok'])
                self.assertEqual(world.db.execute(
                    "SELECT count(*) FROM messages WHERE sender='resident'").fetchone()[0], 1)
            finally:
                world.db.close()

            world = World(path, 7, portrait=True)
            world.autonomous_resident = True
            try:
                fresh = world.observe(8)
                threads = brain.resident_context(fresh)['roomTurns']['threads']
                indexed = {row['messageId']: row for row in threads}
                self.assertEqual(indexed[owner]['lastReplyId'], first['messageId'])
                self.assertFalse(indexed[coach]['perceived'])
                self.assertNotIn('lastReplyId', indexed[coach])
                followup = world.resident_correspondence(
                    dict(answer, text='Just beside the lamp.'), fresh, 9, operation='thought-3')
                self.assertTrue(followup['ok'])
            finally:
                world.db.close()
