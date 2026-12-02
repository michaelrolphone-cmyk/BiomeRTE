import base64
import json
import unittest

from biomerte.api import Context, invoke, send_operational
from biomerte.app import Application
from biomerte.mailbox import PAGE_BYTES, SCAN_LIMIT
from biomerte.store import Fault, encode
from tests import test_runtime


class MailboxPages(unittest.TestCase):
    setUp = test_runtime.Runtime.setUp
    call = test_runtime.Runtime.call

    def send(self, number, address='operator', correlation='window'):
        return self.call('bus.send', {'to': address, 'correlation': correlation, 'body': {'n': number}})

    def page(self, **args):
        return self.call('bus.inbox', dict(address='operator', correlation='window', **args))

    def test_pages_follow_receipts_in_both_directions_across_new_delivery(self):
        first = self.send(1)
        self.send(99, correlation='other')
        self.send(98, address='other')
        second = self.send(2)
        third = self.send(3)
        latest = self.page(limit=2)
        self.assertEqual([m['id'] for m in latest['messages']], [third['id'], second['id']])
        fourth = self.send(4)
        older = self.page(limit=2, **latest['next'])
        self.assertEqual([m['id'] for m in older['messages']], [first['id']])
        self.assertIsNone(older['next'])
        forward = self.page(after=0, limit=2)
        self.assertEqual([m['id'] for m in forward['messages']], [first['id'], second['id']])
        last = self.page(limit=2, **forward['next'])
        self.assertEqual([m['id'] for m in last['messages']], [third['id'], fourth['id']])
        self.assertFalse(last['messages'][0]['read'])
        self.call('bus.ack_message', {'message': third['id']})
        self.assertTrue(self.page(limit=2, **forward['next'])['messages'][0]['read'])
        self.assertIsInstance(self.call('bus.inbox', {'address': 'operator'}), list)

    def test_page_budget_and_oversized_body_roundtrip(self):
        large = self.send('🕷' * PAGE_BYTES)
        self.send('a' * 5100)
        newest = self.send('b' * 5100)
        page = self.page(limit=64)
        self.assertEqual([m['id'] for m in page['messages']], [newest['id']])
        self.assertLess(len(encode(page)), 12000)
        second = self.page(**page['next'])
        omitted = second['messages'][-1]
        self.assertTrue(omitted['body_omitted'])
        self.assertEqual(omitted['id'], large['id'])
        chunks = []
        offset = 0
        while offset is not None:
            piece = self.call('bus.message_get', {'message': large['id'], 'offset': offset})
            chunks.append(base64.b64decode(piece['data']))
            offset = piece['next_offset']
        self.assertEqual(json.loads(b''.join(chunks)), large['body'])

    def test_sparse_mailbox_uses_recipient_index(self):
        def seed(tx):
            for i in range(SCAN_LIMIT + 4):
                tx.emit('test.noise', {'i': i})
        self.a.stores['site'].execute(seed)
        target = self.send('arrived')
        initial = self.page(after=0)
        self.assertEqual([m['id'] for m in initial['messages']], [target['id']])
        self.assertIsNone(initial['next'])
        for args in ({'after': 0, 'before': 2}, {'limit': 0}, {'after': -2}):
            with self.assertRaises(Fault):
                self.page(**args)

    def test_indexed_deliveries_survive_event_gc_in_both_directions(self):
        first, second = self.send(1), self.send(2)
        def discard(tx):
            for msg in (first, second):
                tx.drop('events', '%020d' % msg['delivery_sequence'])
            tx.put('_meta', 'operational_retention', {'event_floor': second['delivery_sequence']})
        self.a.stores['site'].execute(discard)
        forward = self.page(limit=1, after=0)
        backward = self.page(limit=1)
        third = self.send(3)
        self.assertEqual([m['id'] for m in self.page(**forward['next'])['messages']],
                         [second['id'], third['id']])
        self.assertEqual([m['id'] for m in self.page(**backward['next'])['messages']], [first['id']])
        self.assertEqual(self.page(after=backward['high'])['messages'][0]['id'], third['id'])

    def test_upgrade_recovers_known_legacy_sequences_and_pages_unknown_survivors(self):
        first, second, third = self.send(1), self.send(2), self.send(3)
        def older_writer(tx):
            for msg in (first, second, third):
                value = dict(msg)
                del value['delivery_sequence']
                tx.db.execute("UPDATE records SET value=? WHERE kind='messages' AND id=?", (encode(value), msg['id']))
            for msg in (first, third):
                tx.drop('events', '%020d' % msg['delivery_sequence'])
            tx.db.execute('DELETE FROM record_lookup_version WHERE version=4')
        self.a.stores['site'].execute(older_writer)
        self.a = Application(self.home)
        self.a.stores['site'].execute(lambda tx: tx.drop('events', '%020d' % second['delivery_sequence']))
        newest = self.send(4)
        def all_pages(**args):
            entries = []
            while True:
                page = self.page(limit=1, **args)
                entries.extend((m['id'], m['delivery_sequence']) for m in page['messages'])
                if page['next'] is None:
                    return entries
                args = page['next']
        expected = sorted([(first['id'], None), (third['id'], None)]) + [
            (second['id'], second['delivery_sequence']), (newest['id'], newest['delivery_sequence'])]
        self.assertEqual(all_pages(after=0), expected)
        self.assertEqual(all_pages(), expected[::-1])

    def test_old_writer_dirty_rows_are_visible_in_their_current_mailbox(self):
        one, two, three = self.send(1), self.send(2), self.send(3)
        def older_writer(tx):
            moved = dict(one, correlation='other')
            legacy = dict(two)
            del legacy['delivery_sequence']
            for item in (moved, legacy):
                tx.db.execute("UPDATE records SET value=? WHERE kind='messages' AND id=?",
                              (encode(item), item['id']))
        self.a.stores['site'].execute(older_writer)
        self.assertEqual([m['id'] for m in self.page()['messages']], [three['id'], two['id']])
        self.assertEqual([m['id'] for m in self.page(after=0)['messages']], [two['id'], three['id']])
        self.assertEqual(self.call('bus.inbox', {'address': 'operator', 'correlation': 'other'})['messages'][0]['id'],
                         one['id'])

    def test_operational_and_imported_deliveries_use_local_sequence(self):
        store = self.a.stores['site']
        op = store.execute(lambda tx: send_operational(tx, Context(self.a), 'operator', {}, 'window'))
        self.assertEqual(self.page()['messages'][0]['delivery_sequence'], op['delivery_sequence'])
        peer = test_runtime.Runtime.peer(self)
        test_runtime.Runtime.trust(self, self.a, peer, ['sync'])
        test_runtime.Runtime.trust(self, peer, self.a, ['sync', 'sync.mail'])
        for _ in range(4):
            peer.stores['site'].execute(lambda tx: tx.emit('test.noise', {}))
        msg = self.send('signed-mail')
        packet = self.call('sync.export', {'to': peer.node})
        self.call('sync.import', {'packet': packet}, app=peer)
        page = self.call('bus.inbox', {'address': 'operator', 'limit': 1}, app=peer)
        dest = page['messages'][0]
        self.assertEqual(dest['body'], msg['body'])
        event = self.call('bus.event_get', {'sequence': dest['delivery_sequence']}, app=peer)
        self.assertEqual(event['payload']['message'], dest['id'])
        self.assertNotEqual(msg['delivery_sequence'], dest['delivery_sequence'])

    def test_recipient_visibility_and_expiry(self):
        message = self.send('private')
        ctx = Context(self.a, 'other', permissions=['bus.inbox', 'bus.message_get'])
        def check(tx):
            for op, args in (('bus.inbox', {'address': 'operator', 'limit': 1}),
                             ('bus.message_get', {'message': message['id']})):
                with self.assertRaises(Fault) as fault:
                    invoke(tx, ctx, op, args)
                self.assertEqual(fault.exception.status, 403)
            tx.put('messages', message['id'], dict(message, expires_at=1))
        self.a.stores['site'].execute(check)
        self.assertEqual(self.page()['messages'], [])
        with self.assertRaises(Fault):
            self.call('bus.message_get', {'message': message['id']})
