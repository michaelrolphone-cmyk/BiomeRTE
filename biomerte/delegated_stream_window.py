"""A claimed Grok wait may entrust only its two verified subscriptions to a live supervised runner."""

import hashlib
import hmac
import re
import time

from . import delegation_evidence as evidence, lifecycle, providers, shared_streams, streams
from .api import Context, op, send, send_operational, validate, schema
from .store import Fault, digest

MAX_PULSE_GAP = 10
MINIMUM_HOLD = 32 * 60
MAXIMUM_HOLD = 40 * 60
TTL = 1200
RUNNER_COMMAND = (
    'exec /usr/bin/python3 "$HOME/.local/share/biome-mac-terminal/delegated_stream_runner.py" "$1" "$2"'
)


def runner_argv(wait_id, operation):
    return ['/bin/bash', '-c', RUNNER_COMMAND, 'stream-window', wait_id, operation]


def record_marker(tx, ctx, message):
    body = dict(message['body'])
    token = body.pop('completion_token', None)
    message['body'] = body
    wait_id = body.get('delegation_id')
    if not isinstance(wait_id, str):
        return
    window = tx.get('_delegated_stream_windows', wait_id)
    if not window or window['correlation'] != message['correlation']:
        return
    now = time.time()
    if (
        not getattr(ctx, 'authenticated_actor', None)
        or not isinstance(token, str)
        or len(token) > 256
        or not hmac.compare_digest(hashlib.sha256(token.encode()).hexdigest(), window['marker_digest'])
    ):
        raise Fault('Original coordinator completion proof required', 403)
    if now - window['public']['bound_at'] < MINIMUM_HOLD or now - window['last'] > MAX_PULSE_GAP:
        raise Fault('Continuous observation minimum is not satisfied', 409)
    window['marker'] = message['id']
    window['public'].update(
        completion_message=message['id'], marker_at=now, coordinator_actor=ctx.authenticated_actor
    )
    tx.put('_delegated_stream_windows', wait_id, window)


def runner_custody(tx, operation, now):
    action = tx.need('actions', operation)
    custody = action.get('custody', {})
    if (
        action.get('contract') != 'host.terminal.run:1'
        or action.get('state') != 'claimed'
        or custody.get('state') != 'running'
        or not custody.get('runner_pid')
        or not 0 <= now - custody.get('observed_at', 0) <= 30
    ):
        raise Fault('A live supervised terminal runner is required', 409)
    lease = lifecycle.current(tx, action)
    return action, lease


def member(tx, ctx, row):
    lease = tx.need('leases', row['lease'])
    view = shared_streams.lease_readiness(tx, lease)
    grant = streams.valid(tx, ctx, tx.need('_stream_grants', row['session']))
    if (
        lease.get('owner') != ctx.actor
        or lease.get('authenticated_owner', lease['owner']) != evidence.principal(ctx)
        or lease['contract'] != 'robot.vision.stream:1'
        or view['state'] != 'bound'
        or view['generation'] != row['generation']
        or lease.get('shared_owner_released')
        or grant['lease'] != shared_streams.root(tx, lease)['id']
        or grant['generation'] != row['generation']
    ):
        raise Fault('Delegated subscription or session superseded', 409)
    shared_streams.consumer(tx, ctx, grant, lease)
    return grant


@op(
    'delegation.stream_window.start',
    'id:str claimant:str claim_proof:str leases:list sessions:list runner_operation:str',
)
def start(tx, ctx, id, claimant, claim_proof, leases, sessions, runner_operation):
    """Authorize one running signed terminal command to maintain only these two open subscriptions."""
    now = time.time()
    wait = tx.need('waits', id)
    if (
        ctx.permissions is not None
        or not getattr(ctx, 'authenticated_actor', None)
        or wait.get('claim_actor') != evidence.principal(ctx)
        or not evidence.check_live_claim(tx, ctx, wait, claim_proof)
        or len(sessions) != 2
        or not all(isinstance(s, str) and s for s in sessions)
    ):
        raise Fault('Active private claim and two session IDs required', 403)
    action, runner_lease = runner_custody(tx, runner_operation, now)
    if (
        not action.get('stream_runner_ready')
        or now - action['stream_runner_ready']['at'] > 8
        or runner_lease.get('owner') != ctx.actor
        or runner_lease.get('authenticated_owner', runner_lease['owner']) != evidence.principal(ctx)
        or action.get('inputs', {}).get('argv') != runner_argv(id, runner_operation)
    ):
        raise Fault('Runner command must belong to the claimant and identify this wait', 403)
    previous = tx.get('_delegated_stream_windows', id)
    if previous:
        if (
            previous['operation'],
            [r['lease'] for r in previous['members']],
            [r['session'] for r in previous['members']],
        ) != (runner_operation, leases, sessions):
            raise Fault('Conflicting stream window authorization', 409)
        return previous['public']
    correlation = wait.get('context', {}).get('correlation', '')
    marker_digest = wait.get('context', {}).get('completion_token_sha256', '')
    if not re.fullmatch('[a-f0-9]{64}', marker_digest):
        raise Fault('Original coordinator completion proof digest required')
    if wait.get('answer_schema') != {'result': 'obj'}:
        raise Fault('Expected a delegated routine result object', 409)
    message = send(
        tx,
        ctx,
        evidence.WINDOW,
        dict(event='both_bound', delegation_id=id, claimant=claimant, claim_proof=claim_proof, leases=leases),
        correlation,
    )
    members = [dict(row, session=session) for row, session in zip(message['body']['leases'], sessions)]
    for row in members:
        row['expires_at'] = member(tx, ctx, row)['expires_at']
    # Bind the first contact in the measured interval to the actual claimant.
    from .process import delegation_claim
    delegation_claim(tx, ctx, id, claimant, claim_proof)
    public = dict(
        delegation_id=id,
        claimant=claimant,
        runner_operation=runner_operation,
        provider=action['provider'],
        bound_at=message['body']['bound_at'],
        members=members,
        verified_message=message['id'],
        state='active',
        last_sequence=action['stream_runner_ready']['sequence'],
        pulses=0,
        claim_updates=0,
        last_claim_at=now,
        max_claim_gap_s=0,
        max_gap_s=0,
    )
    window = dict(
        owner=ctx.actor,
        principal=evidence.principal(ctx),
        claimant=claimant,
        correlation=correlation,
        operation=runner_operation,
        provider=action['provider'],
        action_generation=action['generation'],
        runner_pid=action['custody']['runner_pid'],
        machine_key=action['stream_runner_ready']['machine_key'],
        proof_digest=digest(claim_proof),
        marker_digest=marker_digest,
        members=members,
        public=public,
        last=now,
        last_claim=now,
        last_report=now,
        marker='',
    )
    tx.put('_delegated_stream_windows', id, window)
    return public


def pulse_result(tx, ctx, window, wait, state, detail):
    public = window['public']
    public.update(state=state, reason=detail, ended_at=time.time())
    public['max_gap_s'] = max(public['max_gap_s'], time.time() - window['last'])
    public['max_claim_gap_s'] = max(public['max_claim_gap_s'], time.time() - window['last_claim'])
    releases = []
    for row in window['members']:
        lease = tx.need('leases', row['lease'])
        current = shared_streams.lease_readiness(tx, lease)
        original = (
            lease.get('owner') == ctx.actor
            and lease.get('authenticated_owner', lease['owner']) == evidence.principal(ctx)
            and current['generation'] == row['generation']
            and not lease.get('shared_owner_released')
            and lease['state'] not in ('released', 'abandoned')
        )
        if original:
            grant = tx.get('_stream_grants', row['session'], {})
            if grant.get('state') == 'open' and grant.get('generation') == row['generation']:
                try:
                    shared_streams.consumer(tx, ctx, grant, lease)
                    streams.close(tx, ctx, row['session'], row['lease'])
                except Fault:
                    pass
            lease = tx.need('leases', row['lease'])
            if lease.get('shared_owner_released') or lease['state'] == 'released':
                evidence.record_release(tx, ctx, lease, row['generation'])
            else:
                providers.release_lease(tx, ctx, row['lease'], lease['generation'])
        latest = tx.need('leases', row['lease'])
        releases.append(
            {
                'lease': row['lease'],
                'state': latest['state'],
                'own_subscription_released': bool(
                    latest.get('shared_owner_released') or latest['state'] == 'released'
                ),
            }
        )
    public['release_results'] = releases
    if getattr(ctx, 'delegated_runner', None):
        public['release_authority'] = {'mode': 'supervised_machine', 'machine_key': ctx.delegated_runner}
    else:
        public['release_authority'] = {'mode': 'expired_grant_cleanup'}
    if state == 'succeeded' and not all(item['own_subscription_released'] for item in releases):
        state, detail = 'failed', 'Release of both original subscriptions was not verified'
        public.update(state=state, reason=detail)
    wait = tx.need('waits', wait['id'])
    if (
        wait.get('state') == 'open'
        and wait.get('claimant') == window['claimant']
        and wait.get('claim_actor') == window['principal']
        and tx.get('_delegation_claim_proofs', wait['id']) == window['proof_digest']
    ):
        if state == 'succeeded':
            result = {'result': dict(public)}
            validate(schema(wait['answer_schema']), result)
            wait.update(state='answered', answer=result)
        else:
            wait.update(state='failed', error=detail)
        tx.put('waits', wait['id'], wait)
    stored = tx.need('waits', wait['id'])
    stored['stream_window_outcome'] = dict(public)
    tx.put('waits', wait['id'], stored)
    tx.drop('_delegated_stream_windows', wait['id'])
    return public


def next_pulse(sequence, previous):
    if type(sequence) is not int or not 1 <= sequence <= (1 << 63) - 1 or sequence > previous + 1:
        raise Fault('Expected the next signed observation sequence', 409)
    return sequence > previous


@op('provider.stream_window.pulse', 'provider:str id:str operation:str sequence:int', receipt='refresh')
def pulse(tx, ctx, provider, id, operation, sequence):
    """Advance an exact window only on a fresh signed call from its executing enrolled provider."""
    if not getattr(ctx, 'machine_key', None) or ctx.actor != provider:
        raise Fault('Enrolled machine signature required', 403)
    window = tx.get('_delegated_stream_windows', id)
    if not window:
        wait = tx.need('waits', id)
        terminal = wait.get('stream_window_outcome', {})
        if terminal.get('provider') == provider and terminal.get('runner_operation') == operation:
            return terminal
        action = tx.need('actions', operation)
        if (
            action.get('provider') != provider
            or action.get('contract') != 'host.terminal.run:1'
            or action.get('inputs', {}).get('argv') != runner_argv(id, operation)
        ):
            raise Fault('Different supervised command', 403)
        if wait.get('state') != 'open' or action.get('state') != 'claimed':
            return {'state': 'stopped'}
        previous = action.get('stream_runner_ready', {})
        if previous and previous['machine_key'] != ctx.machine_key:
            raise Fault('Different enrolled runner machine', 403)
        if next_pulse(sequence, previous.get('sequence', 0)):
            action['stream_runner_ready'] = {
                'at': time.time(),
                'machine_key': ctx.machine_key,
                'sequence': sequence,
            }
            tx.put('actions', operation, action)
        result = {
            'state': 'awaiting_authorization',
            'last_sequence': action['stream_runner_ready']['sequence'],
        }
        endpoint = getattr(ctx.app, 'controller_read_endpoint', None)
        if endpoint:
            result['provider_worker_lan'] = dict(
                endpoint, url=endpoint['url'].removesuffix('/v1/call') + '/v1/provider'
            )
        return result
    if (window['provider'], window['operation'], window['machine_key']) != (
        provider,
        operation,
        ctx.machine_key,
    ):
        raise Fault('Different window provider or runner', 403)
    public = window['public']
    if not next_pulse(sequence, public['last_sequence']):
        return public
    wait, now = tx.need('waits', id), time.time()
    # This internal context is restricted to the previously consented subscriptions below.
    owner = Context(ctx.app, window['owner'], ctx.scope)
    owner.authenticated_actor = window['principal']
    owner.delegated_runner = ctx.machine_key
    try:
        a, _ = runner_custody(tx, operation, now)
        if (a['provider'], a['generation'], a['custody']['runner_pid']) != (
            provider,
            window['action_generation'],
            window['runner_pid'],
        ):
            raise Fault('Supervised runner identity changed', 409)
        if (
            wait.get('state') != 'open'
            or wait.get('claimant') != window['claimant']
            or wait.get('claim_actor') != window['principal']
            or tx.need('runs', wait['run'])['state'] != 'running'
            or tx.get('_delegation_claim_proofs', id) != window['proof_digest']
            or wait.get('contact_deadline', 0) <= now
            or not tx.get('peers', window['principal'], {}).get('enabled')
        ):
            raise Fault('Stream maintenance grant revoked or expired', 403)
        gap = now - window['last']
        public['max_gap_s'] = max(public['max_gap_s'], gap)
        if gap < 0 or gap > MAX_PULSE_GAP:
            raise Fault('Signed runner pulse gap exceeded ten seconds', 409)
        if now - public['bound_at'] > MAXIMUM_HOLD:
            raise Fault('Bounded stream observation ended without coordinator confirmation', 409)
        # Validate both fences before extending either stream.
        for row in window['members']:
            member(tx, owner, row)
        for row in window['members']:
            providers.lease_status(tx, owner, row['lease'])
            renewed = streams.open_stream(tx, owner, row['lease'], TTL, True)
            if renewed['id'] != row['session']:
                raise Fault('Stream session changed during maintenance', 409)
            row.update(expires_at=renewed['expires_at'], observed_at=now)
        public['last_sequence'] = sequence
        public['pulses'] += 1
        public.update(
            last_pulse_at=now,
            machine_key=ctx.machine_key,
            members=window['members'],
            max_gap_s=max(public['max_gap_s'], gap),
        )
        window['last'] = now
        if now - window['last_claim'] >= 60:
            from .process import DELEGATION_CONTACT_SECONDS

            wait['contact_deadline'] = now + DELEGATION_CONTACT_SECONDS
            tx.put('waits', id, wait)
            public['max_claim_gap_s'] = max(public['max_claim_gap_s'], now - window['last_claim'])
            public['last_claim_at'] = now
            window['last_claim'] = now
            public['claim_updates'] += 1
        if now - window['last_report'] >= 50:
            send_operational(
                tx,
                ctx,
                evidence.WINDOW,
                dict(event='runner_observation', **public),
                window['correlation'],
                7200,
            )
            window['last_report'] = now
        if window['marker'] and now - public['bound_at'] >= MINIMUM_HOLD:
            return pulse_result(tx, owner, window, wait, 'succeeded', 'coordinator confirmed the live window')
    except Fault as exc:
        return pulse_result(tx, owner, window, wait, 'failed', str(exc))
    tx.put('_delegated_stream_windows', id, window)
    return public


def expire(tx, ctx):
    # No successful pulse or worker contact can originate from a controller tick.
    for window in tx.rows('_delegated_stream_windows'):
        if time.time() - window['last'] > MAX_PULSE_GAP:
            owner = Context(ctx.app, window['owner'], ctx.scope)
            owner.authenticated_actor = window['principal']
            wait = tx.need('waits', window['public']['delegation_id'])
            pulse_result(tx, owner, window, wait, 'failed', 'Signed runner pulse gap exceeded ten seconds')
