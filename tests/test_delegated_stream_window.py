import hashlib
import tempfile
import time
import unittest
from unittest.mock import patch

from biomerte import delegated_stream_window as window
from biomerte.api import Context, command
from biomerte.app import Application, initialize
from biomerte.store import Fault


class DelegatedStreamWindow(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        initialize(directory.name)
        self.app = Application(directory.name)
        self.app.config.update(stream_gateway_url='wss://router.example', stream_router_secret='x' * 40)
        self.store = self.app.stores['site']
        self.owner = Context(self.app)
        self.owner.authenticated_actor = 'originating-peer'
        self.machine = Context(self.app, 'host-provider', permissions={'provider.stream_window.pulse'})
        self.machine.machine_key = 'machine-fingerprint'
        self.seq = 0
        self.now = time.time()
        clock = patch('time.time', side_effect=lambda: self.now)
        clock.start()
        self.addCleanup(clock.stop)
        plan = [
            dict(task='test-' + r, resource=r, contract='robot.vision.stream:1') for r in ('rover', 'spider')
        ]

        def seed(tx):
            tx.put('peers', 'originating-peer', {'enabled': True})
            tx.put('runs', 'run', {'id': 'run', 'state': 'running'})
            tx.put(
                'waits',
                'wait',
                dict(
                    kind='delegate',
                    id='wait',
                    to='grok',
                    run='run',
                    state='open',
                    answer_schema={'result': 'obj'},
                    contact_deadline=self.now + 900,
                    context={
                        'lease_window': plan,
                        'correlation': 'plan',
                        'completion_token_sha256': hashlib.sha256(b'secret').hexdigest(),
                    },
                ),
            )
            for row in plan:
                r = row['resource']
                tx.put(
                    'offers',
                    r,
                    dict(configuration={'lease_class': 'persistent', 'stream': {'enabled': True}}),
                )
                tx.put(
                    'leases',
                    r,
                    dict(
                        row,
                        id=r,
                        owner='admin',
                        authenticated_owner='originating-peer',
                        provider='vision',
                        offer=r,
                        guard=r,
                        generation=12,
                        state='bound',
                        lease_class='persistent',
                    ),
                )
                tx.put('guards', r, dict(holder=r, generation=12, resource=r))
            tx.put(
                'leases',
                'terminal',
                dict(
                    id='terminal',
                    owner='admin',
                    authenticated_owner='originating-peer',
                    guard='terminal',
                    generation=2,
                    state='bound',
                ),
            )
            tx.put('guards', 'terminal', dict(holder='terminal', generation=2))
            tx.put(
                'actions',
                'runner',
                dict(
                    id='runner',
                    provider='host-provider',
                    lease='terminal',
                    generation=2,
                    state='claimed',
                    contract='host.terminal.run:1',
                    inputs={'argv': window.runner_argv('wait', 'runner')},
                    custody={'state': 'running', 'observed_at': self.now, 'runner_pid': 77},
                ),
            )

        self.store.execute(seed)
        self.claim = dict(id='wait', claimant='receiver', claim_proof='c' * 64)
        self.call('delegation.claim', self.claim)
        self.sessions = [self.call('stream.open', dict(lease=r))['id'] for r in ('rover', 'spider')]
        self.args = dict(
            self.claim, leases=['rover', 'spider'], sessions=self.sessions, runner_operation='runner'
        )
        self.pulse_args = dict(provider='host-provider', id='wait', operation='runner', sequence=0)

    def call(self, name, args, ctx=None):
        self.seq += 1
        return self.store.execute(lambda tx: command(tx, ctx or self.owner, name, args, 'r' + str(self.seq)))

    def update(self, kind, key, **values):
        self.store.execute(lambda tx: tx.put(kind, key, dict(tx.need(kind, key), **values)))

    def pulse(self):
        self.pulse_args['sequence'] += 1
        return self.call('provider.stream_window.pulse', self.pulse_args, self.machine)

    def start(self):
        self.assertEqual(self.pulse()['state'], 'awaiting_authorization')
        return self.call('delegation.stream_window.start', self.args)

    def test_requires_private_claim_enrolled_running_command_and_exact_streams(self):
        with self.assertRaises(Fault):
            self.call('delegation.stream_window.start', self.args)
        self.pulse()
        with self.assertRaises(Fault):
            self.call('delegation.stream_window.start', dict(self.args, claim_proof='guessed'))
        with self.assertRaises(Fault):
            self.call('delegation.stream_window.start', dict(self.args, sessions=self.sessions[::-1]))
        self.update('actions', 'runner', inputs={'argv': ['bash', 'anything', 'wait', 'runner']})
        with self.assertRaises(Fault):
            self.call('delegation.stream_window.start', self.args)
        self.update('actions', 'runner', inputs={'argv': window.runner_argv('wait', 'runner')})
        self.update('leases', 'terminal', authenticated_owner='intruder')
        with self.assertRaises(Fault):
            self.call('delegation.stream_window.start', self.args)
        self.update('leases', 'terminal', authenticated_owner='originating-peer')
        out = self.start()
        self.assertEqual(out['state'], 'active')
        with self.assertRaises(Fault):
            self.call('provider.stream_window.pulse', self.pulse_args, self.owner)
        other = Context(self.app, 'host-provider', permissions=self.machine.permissions)
        other.machine_key = 'wrong-machine'
        with self.assertRaises(Fault):
            self.call('provider.stream_window.pulse', self.pulse_args, other)
        self.assertNotIn(self.claim['claim_proof'], str(out))

    def test_gap_expires_with_no_contact_and_only_own_subscriptions_closed(self):
        self.store.execute(
            lambda tx: tx.put(
                'leases',
                'gui',
                dict(
                    tx.need('leases', 'rover'), id='gui', task='gui', owner='gui-peer', shared_parent='rover'
                ),
            )
        )
        self.start()
        deadline = self.store.execute(lambda tx: tx.need('waits', 'wait')['contact_deadline'])
        self.now += 11
        self.store.execute(lambda tx: window.expire(tx, self.owner))
        self.assertEqual(self.pulse()['state'], 'failed')
        wait = self.store.execute(lambda tx: tx.need('waits', 'wait'))
        self.assertEqual(wait['contact_deadline'], deadline)
        self.assertEqual(wait['state'], 'failed')
        self.assertEqual(self.store.execute(lambda tx: tx.need('leases', 'gui')['state']), 'bound')

    def test_supervision_supersession_and_successive_claim_revocation_fail_closed(self):
        self.start()
        self.update('guards', 'terminal', generation=3)
        self.assertEqual(self.pulse()['state'], 'failed')

    def test_revoked_claim_cannot_be_refreshed_or_failed_on_behalf_of_new_owner(self):
        self.start()
        self.call('delegation.release', self.claim)
        self.assertEqual(self.pulse()['state'], 'failed')
        self.assertEqual(self.store.execute(lambda tx: tx.need('waits', 'wait')['state']), 'open')

    def test_real_renewal_minimum_marker_and_bounded_completion(self):
        start = self.start()
        with self.assertRaises(Fault):
            self.call(
                'bus.send',
                dict(
                    to='automation.grok-lease.window',
                    correlation='plan',
                    body={
                        'event': 'qualification_complete',
                        'delegation_id': 'wait',
                        'completion_token': 'secret',
                    },
                ),
            )
        with patch.object(window, 'MINIMUM_HOLD', 65):
            for i in range(14):
                self.now += 5
                self.update(
                    'actions',
                    'runner',
                    custody={'state': 'running', 'observed_at': self.now, 'runner_pid': 77},
                )
                out = self.pulse()
                self.assertEqual(out['state'], 'active')
            with self.assertRaises(Fault):
                self.call(
                    'bus.send',
                    dict(
                        to='automation.grok-lease.window',
                        correlation='plan',
                        body={
                            'event': 'qualification_complete',
                            'delegation_id': 'wait',
                            'completion_token': 'wrong',
                        },
                    ),
                )
            receipt = self.call(
                'bus.send',
                dict(
                    to='automation.grok-lease.window',
                    correlation='plan',
                    body={
                        'event': 'qualification_complete',
                        'delegation_id': 'wait',
                        'completion_token': 'secret',
                    },
                ),
            )
            self.assertNotIn('secret', str(receipt))
            self.now += 2
            out = self.pulse()
        self.assertEqual(out['state'], 'succeeded')
        self.assertEqual([r['session'] for r in out['members']], self.sessions)
        self.assertEqual(out['claim_updates'], 1)
        self.assertEqual(out['max_claim_gap_s'], 60)
        self.assertEqual(out['last_claim_at'], start['bound_at'] + 60)
        self.assertEqual(out['max_gap_s'], 5)
        self.assertTrue(all(r.get('generation') == 12 for r in out['members']))
        self.assertEqual(self.store.execute(lambda tx: tx.need('waits', 'wait')['state']), 'answered')

    def test_expired_original_stream_and_runner_pid_loss_release_the_owned_lease(self):
        self.start()
        self.update('_stream_grants', self.sessions[0], expires_at=self.now - 1)
        self.update(
            'actions', 'runner', custody={'state': 'running', 'observed_at': self.now, 'runner_pid': 88}
        )
        out = self.pulse()
        self.assertEqual(out['state'], 'failed')
        self.assertTrue(all(r['own_subscription_released'] for r in out['release_results']))

    def test_replay_is_not_fresh_custody_and_finite_deadline_stops_without_marker(self):
        self.start()

        self.pulse_args['sequence'] += 1

        def same_request():
            return self.store.execute(
                lambda tx: command(
                    tx, self.machine, 'provider.stream_window.pulse', self.pulse_args, 'one-signed-pulse'
                )
            )

        self.assertEqual(same_request()['pulses'], 1)
        self.now += 5
        self.assertEqual(same_request()['pulses'], 1)
        with patch.object(window, 'MAXIMUM_HOLD', 3):
            self.assertEqual(self.pulse()['state'], 'failed')

    def test_stale_or_revoked_machine_custody_cannot_extend_original_claim(self):
        self.start()
        self.update(
            'actions', 'runner', custody={'state': 'running', 'observed_at': self.now - 31, 'runner_pid': 77}
        )
        before = self.store.execute(lambda tx: tx.need('waits', 'wait')['contact_deadline'])
        self.assertEqual(self.pulse()['state'], 'failed')
        self.assertEqual(self.store.execute(lambda tx: tx.need('waits', 'wait')['contact_deadline']), before)

    def test_old_signed_observation_after_receipt_retirement_does_not_touch_any_deadline(self):
        self.start()
        old_args = dict(self.pulse_args, sequence=2)
        rid = 'captured-original-envelope'

        def replay():
            return self.store.execute(
                lambda tx: command(tx, self.machine, 'provider.stream_window.pulse', old_args, rid)
            )

        self.assertEqual(replay()['last_sequence'], 2)
        self.pulse_args['sequence'] = 2
        for i in range(184):
            self.now += 5
            self.update(
                'actions', 'runner', custody={'state': 'running', 'observed_at': self.now, 'runner_pid': 77}
            )
            last = self.pulse()
        # The pulse sequence, scoped to this invocation, outlives generic receipt retention.
        self.assertEqual(
            self.store.execute(lambda tx: tx.get('_receipt', window.digest([self.machine.actor, rid]))), None
        )
        self.now += 4
        same = replay()
        self.assertEqual(same, last)
        self.assertEqual(same['last_pulse_at'], self.now - 4)
        with self.assertRaises(Fault):
            self.call(
                'provider.stream_window.pulse',
                dict(self.pulse_args, sequence=last['last_sequence'] + 2),
                self.machine,
            )

    def test_bootstrap_reply_cannot_complete_the_original_wait_while_scoped_runner_is_active(self):
        self.start()
        with self.assertRaisesRegex(Fault, 'observation is still active'):
            self.call('delegation.complete', dict(self.claim, result={'result': {'started': True}}))
        self.assertEqual(self.store.execute(lambda tx: tx.need('waits', 'wait')['state']), 'open')
        closed = self.call(
            'delegation.complete', dict(self.claim, error='Original claimant revoked the observation')
        )
        self.assertEqual(closed['state'], 'failed')
        self.assertEqual(self.pulse()['state'], 'failed')
